// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

//! Native parsing of the entries of FDAT files with bufjson.
//!
//! The document is parsed into Rust values with the GIL released, and the Python objects for its entries are built in
//! batches with it held. Only documents that the caller's Python reader reads without error, and with the same result,
//! are read here. Anything else raises DatFDATError, so that the caller reads the document again with its Python reader,
//! which reports the exact error. This includes invalid JSON, values of the wrong type, duplicate keys whose values the
//! Python reader could resolve differently, an `entries` key before `$fdat`, integers that an i64 cannot hold, numbers
//! too large for a double, nesting deeper than the parser's limit, and errors raised by the entry and item
//! constructors.

use std::borrow::Cow;
use std::collections::HashMap;

use bufjson::lexical::Token;
use bufjson::lexical::fixed::{Content, FixedAnalyzer};
use bufjson::syntax::Parser;
use pyo3::create_exception;
use pyo3::exceptions::{PyException, PyValueError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyFrozenSet, PyString, PyTuple};

create_exception!(frit.native.dat._dat, DatFDATError, PyValueError);

/// The most levels of nested arrays and objects in a value kept from `meta`, counting a private namespace's own object.
const MAX_DEPTH: usize = 64;

/// The largest valid `size` of an item, 2^53 - 1.
const MAX_SIZE: i64 = 0x1f_ffff_ffff_ffff;

/// The number of entries parsed before their Python objects are built.
const BATCH_SIZE: usize = 128;

/// The document is outside the natively supported subset.
struct Fallback;

/// Why parsing stopped early.
enum Stop {
    Fallback,
    Python(PyErr),
}

impl From<Fallback> for Stop {
    fn from(_: Fallback) -> Self {
        Stop::Fallback
    }
}

fn fallback_error() -> PyErr {
    DatFDATError::new_err("FDAT outside the natively supported subset")
}

type Result<T> = std::result::Result<T, Fallback>;

/// The type of the value of a key of a reserved namespace.
#[derive(Clone, Copy)]
enum KeyType {
    Text,
    Integer,
    Any,
}

/// For each reserved namespace of a level, the types of its keys.
type Table = HashMap<String, HashMap<String, KeyType>>;

/// What the caller's reader knows, which decides how values are read.
struct Config {
    major: u64,
    minor: u64,
    hashes: HashMap<String, usize>,
    kinds: Vec<String>,
    statuses: Vec<String>,
    default_kind: usize,
    default_status: usize,
    entry_table: Table,
    item_table: Table,
}

/// A JSON value kept from `meta`.
enum Value {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    Array(Vec<Value>),
    Object(Vec<(String, Value)>),
}

/// The `extra` data of an entry or item, in the order the Python reader adds it.
#[derive(Default)]
struct Extra {
    comment: Option<String>,
    meta: Vec<(String, Value)>,
}

struct Item {
    name: String,
    kind: usize,
    status: usize,
    size: Option<i64>,
    serial: Option<String>,
    hashes: Vec<(String, String)>,
    extra: Extra,
}

struct Entry {
    name: String,
    description: Option<String>,
    parent: Option<String>,
    category: Option<String>,
    serials: Option<Vec<String>>,
    extra: Extra,
    items: Vec<Item>,
}

/// The text of a string token, without its quotes and with its escapes expanded.
fn unquote<'c>(content: &'c Content<&[u8]>) -> Cow<'c, str> {
    if content.is_escaped() {
        let mut text = String::from(content.unescaped());
        text.pop();
        text.remove(0);
        Cow::Owned(text)
    } else {
        let literal = content.literal();
        Cow::Borrowed(&literal[1..literal.len() - 1])
    }
}

enum Number {
    Int(i64),
    Float(f64),
}

/// Parse a number token as the Python reader does, rejecting values that it rejects or that an i64 cannot hold.
fn number(literal: &str) -> Result<Number> {
    if literal.bytes().any(|c| matches!(c, b'.' | b'e' | b'E')) {
        // Both Python and Rust round to the nearest double.
        match literal.parse::<f64>() {
            Ok(value) if value.is_finite() => Ok(Number::Float(value)),
            _ => Err(Fallback),
        }
    } else {
        literal.parse().map(Number::Int).map_err(|_| Fallback)
    }
}

/// Record that a known key of an object was read, rejecting a duplicate.
fn seen(mask: &mut u16, bit: u16) -> Result<()> {
    if *mask & bit != 0 {
        return Err(Fallback);
    }
    *mask |= bit;
    Ok(())
}

/// Record a name in a list of unique names, rejecting a duplicate.
fn unique(names: &mut Vec<String>, name: &str) -> Result<()> {
    if names.iter().any(|seen| seen == name) {
        return Err(Fallback);
    }
    names.push(name.to_owned());
    Ok(())
}

fn record(names: &mut Vec<String>, name: String) {
    if !names.contains(&name) {
        names.push(name);
    }
}

/// Parses a document into Rust values, without using Python.
struct Reader<'a, 'c> {
    parser: Parser<FixedAnalyzer<&'a [u8]>>,
    config: &'c Config,
    newer: bool,
    unknown_hashes: Vec<String>,
    unknown_kinds: Vec<String>,
    unknown_statuses: Vec<String>,
}

impl<'a> Reader<'a, '_> {
    fn next(&mut self) -> Result<Token> {
        match self.parser.next_meaningful() {
            Token::Err => Err(Fallback),
            token => Ok(token),
        }
    }

    /// Read the next key of an object, or return None at its end.
    fn key(&mut self) -> Result<Option<String>> {
        match self.next()? {
            Token::ObjEnd => Ok(None),
            Token::Str => Ok(Some(unquote(&self.parser.content()).into_owned())),
            _ => Err(Fallback),
        }
    }

    /// Read the next key of an object without copying it, or return None at its end.
    fn field(&mut self) -> Result<Option<Content<&'a [u8]>>> {
        match self.next()? {
            Token::ObjEnd => Ok(None),
            Token::Str => Ok(Some(self.parser.content())),
            _ => Err(Fallback),
        }
    }

    fn string(&self) -> String {
        unquote(&self.parser.content()).into_owned()
    }

    /// Skip a value whose first token is `token`, checking its numbers as the Python reader does.
    fn skip(&mut self, token: Token) -> Result<()> {
        let mut depth = 0usize;
        let mut token = token;
        loop {
            match token {
                Token::ObjBegin | Token::ArrBegin => depth += 1,
                Token::ObjEnd | Token::ArrEnd => depth -= 1,
                Token::Num => {
                    number(self.parser.content().literal())?;
                }
                _ => {}
            }
            if depth == 0 {
                return Ok(());
            }
            token = self.next()?;
        }
    }

    /// Read a string or null value.
    fn text(&self, token: Token) -> Result<Option<String>> {
        match token {
            Token::LitNull => Ok(None),
            Token::Str => Ok(Some(self.string())),
            _ => Err(Fallback),
        }
    }

    /// Read a value kept from `meta`, with at most `depth` levels of nested arrays and objects.
    fn value(&mut self, token: Token, depth: usize) -> Result<Value> {
        Ok(match token {
            Token::LitNull => Value::Null,
            Token::LitTrue => Value::Bool(true),
            Token::LitFalse => Value::Bool(false),
            Token::Str => Value::Str(self.string()),
            Token::Num => match number(self.parser.content().literal())? {
                Number::Int(value) => Value::Int(value),
                Number::Float(value) => Value::Float(value),
            },
            Token::ObjBegin if depth > 0 => {
                let mut members = Vec::new();
                while let Some(key) = self.key()? {
                    let token = self.next()?;
                    // Duplicate keys are kept as they are, and resolved the same way as Python's JSON parser does
                    // when the object is built.
                    members.push((key, self.value(token, depth - 1)?));
                }
                Value::Object(members)
            }
            Token::ArrBegin if depth > 0 => {
                let mut values = Vec::new();
                loop {
                    match self.next()? {
                        Token::ArrEnd => break,
                        token => values.push(self.value(token, depth - 1)?),
                    }
                }
                Value::Array(values)
            }
            _ => return Err(Fallback),
        })
    }

    /// Read a `meta` object into `extra`.
    fn meta(&mut self, token: Token, item: bool, extra: &mut Extra) -> Result<()> {
        match token {
            Token::LitNull => return Ok(()),
            Token::ObjBegin => {}
            _ => return Err(Fallback),
        }
        let config = self.config;
        let table = if item {
            &config.item_table
        } else {
            &config.entry_table
        };
        let mut namespaces = Vec::new();
        while let Some(namespace) = self.key()? {
            // The Python reader only reads the last value of a duplicate namespace.
            unique(&mut namespaces, &namespace)?;
            match self.next()? {
                Token::LitNull => continue,
                Token::ObjBegin => {}
                _ => return Err(Fallback),
            }
            if let Some(keys) = table.get(&namespace) {
                let mut names = Vec::new();
                while let Some(key) = self.key()? {
                    let token = self.next()?;
                    let Some(&key_type) = keys.get(&key) else {
                        self.skip(token)?;
                        continue;
                    };
                    unique(&mut names, &key)?;
                    let valid = match (key_type, token) {
                        (_, Token::LitNull) => continue,
                        (KeyType::Text, Token::Str) | (KeyType::Any, _) => true,
                        (KeyType::Integer, Token::Num) => {
                            matches!(number(self.parser.content().literal())?, Number::Int(_))
                        }
                        _ => false,
                    };
                    if !valid {
                        return Err(Fallback);
                    }
                    let value = self.value(token, MAX_DEPTH)?;
                    extra.meta.push((key, value));
                }
            } else if namespace.starts_with("x-") {
                let value = self.value(Token::ObjBegin, MAX_DEPTH)?;
                extra.meta.push((format!("meta:{namespace}"), value));
            } else {
                self.skip(Token::ObjBegin)?;
            }
        }
        Ok(())
    }

    fn hashes(&mut self, token: Token) -> Result<Vec<(String, String)>> {
        let mut hashes = Vec::new();
        match token {
            Token::LitNull => return Ok(hashes),
            Token::ObjBegin => {}
            _ => return Err(Fallback),
        }
        // The names of hashes whose value is null, which are not kept but still count as duplicates.
        let mut nulls: Vec<String> = Vec::new();
        while let Some(content) = self.field()? {
            let name = unquote(&content);
            let token = self.next()?;
            let Some(&length) = self.config.hashes.get(name.as_ref()) else {
                self.skip(token)?;
                record(&mut self.unknown_hashes, name.into_owned());
                continue;
            };
            // The Python reader only reads the last value of a duplicate hash.
            if hashes.iter().any(|(seen, _)| *seen == name)
                || nulls.iter().any(|seen| *seen == name)
            {
                return Err(Fallback);
            }
            match token {
                Token::LitNull => nulls.push(name.into_owned()),
                Token::Str => {
                    let content = self.parser.content();
                    let digest = unquote(&content);
                    if digest.len() != length || !digest.bytes().all(|c| c.is_ascii_hexdigit()) {
                        return Err(Fallback);
                    }
                    hashes.push((name.into_owned(), digest.to_ascii_lowercase()));
                }
                _ => return Err(Fallback),
            }
        }
        Ok(hashes)
    }

    /// Read a kind or dump status, returning its index in the known values.
    fn enumerated(&mut self, token: Token, status: bool) -> Result<usize> {
        let config = self.config;
        let (values, default) = if status {
            (&config.statuses, config.default_status)
        } else {
            (&config.kinds, config.default_kind)
        };
        match token {
            Token::LitNull => Ok(default),
            Token::Str => {
                let value = self.string();
                if let Some(index) = values.iter().position(|known| *known == value) {
                    Ok(index)
                } else if self.newer {
                    // Unknown values of a newer minor version are read as the default.
                    let unknown = if status {
                        &mut self.unknown_statuses
                    } else {
                        &mut self.unknown_kinds
                    };
                    record(unknown, value);
                    Ok(default)
                } else {
                    Err(Fallback)
                }
            }
            _ => Err(Fallback),
        }
    }

    fn item(&mut self, token: Token) -> Result<Item> {
        if token != Token::ObjBegin {
            return Err(Fallback);
        }
        let mut item = Item {
            name: String::new(),
            kind: self.config.default_kind,
            status: self.config.default_status,
            size: None,
            serial: None,
            hashes: Vec::new(),
            extra: Extra::default(),
        };
        let mut mask = 0u16;
        while let Some(content) = self.field()? {
            let key = unquote(&content);
            let token = self.next()?;
            match key.as_ref() {
                "name" => {
                    seen(&mut mask, 1)?;
                    item.name = self.text(token)?.ok_or(Fallback)?;
                }
                "kind" => {
                    seen(&mut mask, 2)?;
                    item.kind = self.enumerated(token, false)?;
                }
                "status" => {
                    seen(&mut mask, 4)?;
                    item.status = self.enumerated(token, true)?;
                }
                "size" => {
                    seen(&mut mask, 8)?;
                    item.size = match token {
                        Token::LitNull => None,
                        Token::Num => match number(self.parser.content().literal())? {
                            Number::Int(size @ 0..=MAX_SIZE) => Some(size),
                            _ => return Err(Fallback),
                        },
                        _ => return Err(Fallback),
                    };
                }
                "serial" => {
                    seen(&mut mask, 16)?;
                    item.serial = self.text(token)?;
                }
                "hashes" => {
                    seen(&mut mask, 32)?;
                    item.hashes = self.hashes(token)?;
                }
                "comment" => {
                    seen(&mut mask, 64)?;
                    item.extra.comment = self.text(token)?;
                }
                "meta" => {
                    seen(&mut mask, 128)?;
                    self.meta(token, true, &mut item.extra)?;
                }
                _ => self.skip(token)?,
            }
        }
        if mask & 1 == 0 {
            return Err(Fallback);
        }
        Ok(item)
    }

    fn entry(&mut self, token: Token) -> Result<Entry> {
        if token != Token::ObjBegin {
            return Err(Fallback);
        }
        let mut entry = Entry {
            name: String::new(),
            description: None,
            parent: None,
            category: None,
            serials: None,
            extra: Extra::default(),
            items: Vec::new(),
        };
        let mut mask = 0u16;
        while let Some(content) = self.field()? {
            let key = unquote(&content);
            let token = self.next()?;
            match key.as_ref() {
                "name" => {
                    seen(&mut mask, 1)?;
                    entry.name = self.text(token)?.ok_or(Fallback)?;
                }
                "description" => {
                    seen(&mut mask, 2)?;
                    entry.description = self.text(token)?;
                }
                "parent" => {
                    seen(&mut mask, 4)?;
                    entry.parent = self.text(token)?;
                }
                "category" => {
                    seen(&mut mask, 8)?;
                    entry.category = self.text(token)?;
                }
                "serials" => {
                    seen(&mut mask, 16)?;
                    entry.serials = match token {
                        Token::LitNull => None,
                        Token::ArrBegin => {
                            let mut serials = Vec::new();
                            loop {
                                match self.next()? {
                                    Token::ArrEnd => break,
                                    Token::Str => serials.push(self.string()),
                                    _ => return Err(Fallback),
                                }
                            }
                            Some(serials)
                        }
                        _ => return Err(Fallback),
                    };
                }
                "comment" => {
                    seen(&mut mask, 32)?;
                    entry.extra.comment = self.text(token)?;
                }
                "meta" => {
                    seen(&mut mask, 64)?;
                    self.meta(token, false, &mut entry.extra)?;
                }
                "items" => {
                    seen(&mut mask, 128)?;
                    match token {
                        Token::LitNull => {}
                        Token::ArrBegin => loop {
                            match self.next()? {
                                Token::ArrEnd => break,
                                token => entry.items.push(self.item(token)?),
                            }
                        },
                        _ => return Err(Fallback),
                    }
                }
                _ => self.skip(token)?,
            }
        }
        if mask & 1 == 0 {
            return Err(Fallback);
        }
        Ok(entry)
    }

    /// Read the version, recording whether its minor version is newer than the caller's.
    fn version(&mut self, token: Token) -> Result<()> {
        if token != Token::Str {
            return Err(Fallback);
        }
        let content = self.parser.content();
        let text = unquote(&content);
        let (major, minor) = text.split_once('.').ok_or(Fallback)?;
        let canonical = |part: &str| {
            !part.is_empty()
                && part.bytes().all(|c| c.is_ascii_digit())
                && (part == "0" || !part.starts_with('0'))
        };
        if !canonical(major)
            || !canonical(minor)
            || major.parse::<u64>().ok() != Some(self.config.major)
        {
            return Err(Fallback);
        }
        // The Python reader decides how to treat a minor version too long for a u64.
        self.newer = minor.parse::<u64>().map_err(|_| Fallback)? > self.config.minor;
        Ok(())
    }

    /// Read the document, passing each batch of entries to `emit`.
    fn document(
        &mut self,
        mut emit: impl FnMut(&mut Vec<Entry>) -> PyResult<()>,
    ) -> std::result::Result<(), Stop> {
        if self.next()? != Token::ObjBegin {
            return Err(Stop::Fallback);
        }
        let mut mask = 0u16;
        let mut entries = Vec::with_capacity(BATCH_SIZE);
        while let Some(content) = self.field()? {
            let key = unquote(&content);
            let token = self.next()?;
            match key.as_ref() {
                "$fdat" => {
                    seen(&mut mask, 1)?;
                    self.version(token)?;
                }
                "entries" => {
                    seen(&mut mask, 2)?;
                    // The version decides how unknown kinds and statuses are read, so it must come first.
                    if mask & 1 == 0 {
                        return Err(Stop::Fallback);
                    }
                    match token {
                        Token::LitNull => {}
                        Token::ArrBegin => loop {
                            match self.next()? {
                                Token::ArrEnd => break,
                                token => entries.push(self.entry(token)?),
                            }
                            if entries.len() == BATCH_SIZE {
                                emit(&mut entries).map_err(Stop::Python)?;
                            }
                        },
                        _ => return Err(Stop::Fallback),
                    }
                }
                // The header, read separately by the caller, is only checked for valid JSON, as are unknown keys.
                _ => self.skip(token)?,
            }
        }
        if mask & 1 == 0 || self.next()? != Token::Eof {
            return Err(Stop::Fallback);
        }
        if !entries.is_empty() {
            emit(&mut entries).map_err(Stop::Python)?;
        }
        Ok(())
    }
}

/// Builds the Python objects for parsed entries.
struct Builder<'py> {
    entry_type: Bound<'py, PyAny>,
    item_type: Bound<'py, PyAny>,
    kinds: Vec<Bound<'py, PyAny>>,
    statuses: Vec<Bound<'py, PyAny>>,
    frozendict: Bound<'py, PyAny>,
    empty: Bound<'py, PyAny>,
    /// One empty frozenset shared between every entry without serial numbers, as each one is tracked by the garbage
    /// collector.
    no_serials: Bound<'py, PyAny>,
}

impl<'py> Builder<'py> {
    /// Freeze a dict, sharing one empty frozendict between every empty one.
    fn frozen(&self, dict: Bound<'py, PyDict>) -> PyResult<Bound<'py, PyAny>> {
        if dict.is_empty() {
            Ok(self.empty.clone())
        } else {
            self.frozendict.call1((dict,))
        }
    }

    /// Build a value as the Python reader keeps it: objects as frozendicts and arrays as tuples.
    fn value(&self, value: Value) -> PyResult<Bound<'py, PyAny>> {
        let py = self.entry_type.py();
        Ok(match value {
            Value::Null => py.None().into_bound(py),
            Value::Bool(value) => value.into_pyobject(py)?.to_owned().into_any(),
            Value::Int(value) => value.into_pyobject(py)?.into_any(),
            Value::Float(value) => value.into_pyobject(py)?.into_any(),
            Value::Str(value) => PyString::new(py, &value).into_any(),
            Value::Array(values) => PyTuple::new(
                py,
                values
                    .into_iter()
                    .map(|value| self.value(value))
                    .collect::<PyResult<Vec<_>>>()?,
            )?
            .into_any(),
            Value::Object(members) => {
                let dict = PyDict::new(py);
                for (key, value) in members {
                    dict.set_item(key, self.value(value)?)?;
                }
                self.frozen(dict)?
            }
        })
    }

    fn extra(&self, extra: Extra) -> PyResult<Bound<'py, PyAny>> {
        let py = self.entry_type.py();
        let dict = PyDict::new(py);
        if let Some(comment) = extra.comment {
            dict.set_item(intern!(py, "comment"), comment)?;
        }
        for (key, value) in extra.meta {
            dict.set_item(key, self.value(value)?)?;
        }
        self.frozen(dict)
    }

    fn item(&self, item: Item) -> PyResult<Bound<'py, PyAny>> {
        let py = self.item_type.py();
        let kwargs = PyDict::new(py);
        let hashes = PyDict::new(py);
        for (name, digest) in item.hashes {
            hashes.set_item(name, digest)?;
        }
        kwargs.set_item(intern!(py, "name"), item.name)?;
        kwargs.set_item(intern!(py, "size"), item.size)?;
        kwargs.set_item(intern!(py, "hashes"), self.frozen(hashes)?)?;
        kwargs.set_item(intern!(py, "kind"), &self.kinds[item.kind])?;
        kwargs.set_item(intern!(py, "dump_status"), &self.statuses[item.status])?;
        kwargs.set_item(intern!(py, "serial"), item.serial)?;
        kwargs.set_item(intern!(py, "extra"), self.extra(item.extra)?)?;
        self.item_type.call((), Some(&kwargs))
    }

    fn entry(&self, entry: Entry) -> PyResult<Bound<'py, PyAny>> {
        let py = self.entry_type.py();
        let kwargs = PyDict::new(py);
        let items = entry
            .items
            .into_iter()
            .map(|item| self.item(item))
            .collect::<PyResult<Vec<_>>>()?;
        kwargs.set_item(
            intern!(py, "description"),
            entry.description.as_ref().unwrap_or(&entry.name),
        )?;
        kwargs.set_item(intern!(py, "name"), entry.name)?;
        kwargs.set_item(intern!(py, "items"), PyTuple::new(py, items)?)?;
        kwargs.set_item(intern!(py, "parent"), entry.parent)?;
        kwargs.set_item(intern!(py, "category"), entry.category)?;
        let serials = match entry.serials {
            Some(serials) if !serials.is_empty() => PyFrozenSet::new(py, serials)?.into_any(),
            _ => self.no_serials.clone(),
        };
        kwargs.set_item(intern!(py, "serials"), serials)?;
        kwargs.set_item(intern!(py, "extra"), self.extra(entry.extra)?)?;
        self.entry_type.call((), Some(&kwargs))
    }
}

/// Iterate over the (key, value) pairs of a mapping.
fn pairs<'py>(mapping: &Bound<'py, PyAny>) -> PyResult<Vec<(String, Bound<'py, PyAny>)>> {
    mapping
        .call_method0(intern!(mapping.py(), "items"))?
        .try_iter()?
        .map(|pair| pair?.extract())
        .collect()
}

fn table(tables: &Bound<'_, PyAny>, level: &str) -> PyResult<Table> {
    let mut result = Table::new();
    for (namespace, keys) in pairs(&tables.get_item(level)?)? {
        let mut types = HashMap::new();
        for (key, key_type) in pairs(&keys)? {
            let key_type = match key_type.extract::<String>()?.as_str() {
                "text" => KeyType::Text,
                "integer" => KeyType::Integer,
                "any" => KeyType::Any,
                other => {
                    return Err(PyValueError::new_err(format!(
                        "unknown namespace key type {other:?}"
                    )));
                }
            };
            types.insert(key, key_type);
        }
        result.insert(namespace, types);
    }
    Ok(result)
}

/// Split a mapping of known values into their names and objects, with the index of `default`.
type Known<'py> = (Vec<String>, Vec<Bound<'py, PyAny>>, usize);

fn known<'py>(mapping: &Bound<'py, PyAny>, default: &str) -> PyResult<Known<'py>> {
    let (names, objects): (Vec<_>, Vec<_>) = pairs(mapping)?.into_iter().unzip();
    let index = names
        .iter()
        .position(|name| name == default)
        .ok_or_else(|| {
            PyValueError::new_err(format!("the known values do not include {default:?}"))
        })?;
    Ok((names, objects, index))
}

type Parsed<'py> = (
    Bound<'py, PyTuple>,
    Bound<'py, PyFrozenSet>,
    Bound<'py, PyFrozenSet>,
    Bound<'py, PyFrozenSet>,
);

#[pyfunction]
#[pyo3(signature = (data, version, hash_registry, tables, kinds, statuses, entry_type, item_type, /))]
#[allow(clippy::too_many_arguments)]
pub fn parse_fdat<'py>(
    data: Bound<'py, PyBytes>,
    version: (u64, u64),
    hash_registry: Bound<'py, PyAny>,
    tables: Bound<'py, PyAny>,
    kinds: Bound<'py, PyAny>,
    statuses: Bound<'py, PyAny>,
    entry_type: Bound<'py, PyAny>,
    item_type: Bound<'py, PyAny>,
) -> PyResult<Parsed<'py>> {
    let py = data.py();
    let mut hashes = HashMap::new();
    for (name, length) in pairs(&hash_registry)? {
        hashes.insert(name, length.extract()?);
    }
    let (kind_names, kind_objects, default_kind) = known(&kinds, "rom")?;
    let (status_names, status_objects, default_status) = known(&statuses, "good")?;
    let config = Config {
        major: version.0,
        minor: version.1,
        hashes,
        kinds: kind_names,
        statuses: status_names,
        default_kind,
        default_status,
        entry_table: table(&tables, "entry")?,
        item_table: table(&tables, "item")?,
    };
    let frozendict = py
        .import(intern!(py, "builtins"))?
        .getattr(intern!(py, "frozendict"))?;
    let empty = frozendict.call0()?.unbind();
    let no_serials = PyFrozenSet::empty(py)?.into_any().unbind();
    let frozendict = frozendict.unbind();
    let entry_type = entry_type.unbind();
    let item_type = item_type.unbind();
    let kind_objects: Vec<Py<PyAny>> = kind_objects.into_iter().map(Bound::unbind).collect();
    let status_objects: Vec<Py<PyAny>> = status_objects.into_iter().map(Bound::unbind).collect();

    // Bytes objects are immutable, so the data can be read while other threads run.
    let bytes = data.as_bytes();
    let bytes = bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes);
    let mut reader = Reader {
        parser: FixedAnalyzer::new(bytes).into_parser(),
        config: &config,
        newer: false,
        unknown_hashes: Vec::new(),
        unknown_kinds: Vec::new(),
        unknown_statuses: Vec::new(),
    };
    let mut objects = Vec::new();
    let result = py.detach(|| {
        reader.document(|entries| {
            Python::attach(|py| {
                let builder = Builder {
                    entry_type: entry_type.bind(py).clone(),
                    item_type: item_type.bind(py).clone(),
                    kinds: kind_objects
                        .iter()
                        .map(|kind| kind.bind(py).clone())
                        .collect(),
                    statuses: status_objects
                        .iter()
                        .map(|status| status.bind(py).clone())
                        .collect(),
                    frozendict: frozendict.bind(py).clone(),
                    empty: empty.bind(py).clone(),
                    no_serials: no_serials.bind(py).clone(),
                };
                for entry in entries.drain(..) {
                    objects.push(builder.entry(entry)?.unbind());
                }
                Ok(())
            })
        })
    });
    match result {
        Ok(()) => {}
        Err(Stop::Fallback) => return Err(fallback_error()),
        // The Python reader reports errors raised while building entries with their location.
        Err(Stop::Python(error)) if error.is_instance_of::<PyException>(py) => {
            return Err(fallback_error());
        }
        Err(Stop::Python(error)) => return Err(error),
    }
    Ok((
        PyTuple::new(py, objects)?,
        PyFrozenSet::new(py, reader.unknown_hashes)?,
        PyFrozenSet::new(py, reader.unknown_kinds)?,
        PyFrozenSet::new(py, reader.unknown_statuses)?,
    ))
}
