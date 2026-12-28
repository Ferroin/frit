// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

mod fdat;

use std::collections::{HashMap, HashSet};
use std::io::{self, BufReader, Read};

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyFrozenSet, PyTuple};
use pyo3::{create_exception, intern};
use quick_xml::Reader;
use quick_xml::escape::resolve_xml_entity;
use quick_xml::events::{BytesStart, Event};

create_exception!(frit.native.dat._dat, DatXMLError, PyValueError);

type Attributes = Vec<(String, String)>;
type Declarations = HashMap<String, Vec<(String, bool, Option<String>)>>;

struct Element {
    tag: String,
    attributes: Attributes,
    text: String,
}

struct Entry {
    element: Element,
    children: Vec<Element>,
}

fn unsupported() -> PyErr {
    DatXMLError::new_err("XML outside the supported DAT subset")
}

fn valid_character(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\r' | '\u{20}'..='\u{d7ff}' | '\u{e000}'..='\u{fffd}' | '\u{10000}'..='\u{10ffff}')
}

fn xml_space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\r' | '\n')
}

fn python_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

fn name(name: &str) -> PyResult<&str> {
    let Some((first, rest)) = name.as_bytes().split_first() else {
        return Err(unsupported());
    };
    if !(first.is_ascii_alphabetic() || *first == b'_')
        || !rest
            .iter()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'.' | b'_'))
    {
        return Err(unsupported());
    }
    Ok(name)
}

fn reference(reference: &str) -> PyResult<char> {
    let character = if let Some(number) = reference.strip_prefix('#') {
        let (digits, radix) = number
            .strip_prefix('x')
            .map_or((number, 10), |hex| (hex, 16));
        if digits.is_empty() || !digits.bytes().all(|c| (c as char).is_digit(radix)) {
            return Err(unsupported());
        }
        u32::from_str_radix(digits, radix)
            .ok()
            .and_then(char::from_u32)
    } else {
        resolve_xml_entity(reference).and_then(|text| text.chars().next())
    };
    character
        .filter(|c| valid_character(*c))
        .ok_or_else(unsupported)
}

fn attribute_value(raw: &str) -> PyResult<String> {
    // Normalize literal whitespace before expanding character references.
    if !raw.chars().all(valid_character) {
        return Err(unsupported());
    }
    if !raw
        .bytes()
        .any(|b| matches!(b, b'&' | b'\r' | b'\n' | b'\t'))
    {
        return Ok(raw.to_owned());
    }
    let mut value = String::with_capacity(raw.len());
    let mut chunks = raw.split('&');
    value.push_str(
        &chunks
            .next()
            .unwrap_or_default()
            .replace("\r\n", "\n")
            .replace(['\r', '\n', '\t'], " "),
    );
    for chunk in chunks {
        let (entity, literal) = chunk.split_once(';').ok_or_else(unsupported)?;
        value.push(reference(entity)?);
        value.push_str(
            &literal
                .replace("\r\n", "\n")
                .replace(['\r', '\n', '\t'], " "),
        );
    }
    Ok(value)
}

fn element(start: &BytesStart<'_>, declarations: &Declarations) -> PyResult<Element> {
    let tag = name(start.name().into_inner())?.to_owned();
    let mut attributes = Vec::new();
    let mut end = start.as_ptr() as usize + tag.len();
    for attribute in start.attributes() {
        let attribute = attribute.map_err(|_| unsupported())?;
        let key = attribute.key.into_inner();
        // quick-xml accepts adjacent attributes without a separating space.
        if key.as_ptr() as usize <= end || key == "xmlns" || attribute.value.contains('<') {
            return Err(unsupported());
        }
        end = attribute.value.as_ptr() as usize + attribute.value.len() + 1;
        attributes.push((name(key)?.to_owned(), attribute_value(&attribute.value)?));
    }
    if let Some(declarations) = declarations.get(&tag) {
        for (key, cdata, default) in declarations {
            if let Some((_, value)) = attributes.iter_mut().find(|(attr, _)| attr == key) {
                if !cdata {
                    *value = value
                        .split(' ')
                        .filter(|part| !part.is_empty())
                        .collect::<Vec<_>>()
                        .join(" ");
                }
            } else if let Some(value) = default {
                attributes.push((key.clone(), value.clone()));
            }
        }
    }
    Ok(Element {
        tag,
        attributes,
        text: String::new(),
    })
}

// Keep only the prolog and one read buffer while parsing the stream.
struct Input {
    read: Py<PyAny>,
    prefix: Option<Vec<u8>>,
    error: Option<PyErr>,
}

impl Read for Input {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let result = Python::attach(|py| -> PyResult<usize> {
            let value = self.read.call1(py, (buffer.len(),))?;
            let bytes = value.bind(py).cast::<PyBytes>()?.as_bytes();
            let target = buffer
                .get_mut(..bytes.len())
                .ok_or_else(|| PyValueError::new_err("Read returned more bytes than requested"))?;
            target.copy_from_slice(bytes);
            if let Some(prefix) = &mut self.prefix {
                prefix.extend_from_slice(bytes);
            }
            Ok(bytes.len())
        });
        result.map_err(|error| {
            self.error = Some(error);
            io::Error::other("DAT stream read failed")
        })
    }
}

fn parse(
    reader: &mut Reader<BufReader<Input>>,
    root: &str,
    prolog: &Py<PyAny>,
    mut emit: impl FnMut(&mut Vec<Entry>) -> PyResult<()>,
) -> PyResult<()> {
    const BATCH_SIZE: usize = 128;
    let mut buffer = Vec::new();
    reader.config_mut().enable_all_checks(true);
    reader.config_mut().expand_empty_elements = true;
    let mut entries = Vec::with_capacity(BATCH_SIZE);
    let mut entry: Option<Entry> = None;
    let mut depth = 0;
    let mut seen_root = false;
    let mut declarations = Declarations::new();
    let mut child_text = false;

    loop {
        let position = reader.buffer_position() as usize;
        match reader
            .read_event_into(&mut buffer)
            .map_err(|_| unsupported())?
        {
            Event::Start(start) => {
                if depth == 0 {
                    if seen_root || start.name().into_inner() != root {
                        return Err(unsupported());
                    }
                    seen_root = true;
                    // Expat handles declaration and DTD syntax, and supplies attribute defaults.
                    let input = reader
                        .get_mut()
                        .get_mut()
                        .prefix
                        .take()
                        .ok_or_else(unsupported)?;
                    // The buffered reader's byte position excludes the UTF-8 BOM.
                    let end = position
                        + if input.starts_with(b"\xef\xbb\xbf") {
                            3
                        } else {
                            0
                        };
                    declarations = Python::attach(|py| -> PyResult<_> {
                        let prefix = input.get(..end).ok_or_else(unsupported)?;
                        prolog
                            .call1(py, (PyBytes::new(py, prefix), root))?
                            .extract(py)
                    })?;
                }
                let node = element(&start, &declarations)?;
                if depth == 1 && matches!(node.tag.as_str(), "game" | "machine") {
                    entry = Some(Entry {
                        element: node,
                        children: Vec::new(),
                    });
                } else if let Some(entry) = &mut entry {
                    if depth == 2 {
                        entry.children.push(node);
                        child_text = true;
                    } else {
                        child_text = false;
                    }
                }
                depth += 1;
            }
            Event::End(_) => {
                depth -= 1;
                if depth == 1 {
                    entries.extend(entry.take());
                    if entries.len() == BATCH_SIZE {
                        emit(&mut entries)?;
                    }
                }
            }
            Event::Text(text) => {
                let text = text.xml10_content();
                if !text.chars().all(valid_character)
                    || text.contains("]]>")
                    || (depth == 0 && !text.chars().all(xml_space))
                {
                    return Err(unsupported());
                }
                if depth == 3
                    && child_text
                    && let Some(child) = entry.as_mut().and_then(|entry| entry.children.last_mut())
                {
                    child.text.push_str(&text);
                }
            }
            Event::CData(text) if depth != 0 => {
                let text = text.xml10_content();
                if !text.chars().all(valid_character) {
                    return Err(unsupported());
                }
                if depth == 3
                    && child_text
                    && let Some(child) = entry.as_mut().and_then(|entry| entry.children.last_mut())
                {
                    child.text.push_str(&text);
                }
            }
            Event::GeneralRef(entity) if depth != 0 => {
                let character = reference(&entity)?;
                if depth == 3
                    && child_text
                    && let Some(child) = entry.as_mut().and_then(|entry| entry.children.last_mut())
                {
                    child.text.push(character);
                }
            }
            Event::Decl(_) | Event::DocType(_) | Event::PI(_) if !seen_root => {}
            Event::Comment(comment) if !comment.ends_with('-') => {
                if !comment.chars().all(valid_character) {
                    return Err(unsupported());
                }
            }
            Event::Eof if seen_root && depth == 0 => return emit(&mut entries),
            _ => return Err(unsupported()),
        }
        buffer.clear();
    }
}

struct Constructors<'py> {
    entry: Bound<'py, PyAny>,
    item: Bound<'py, PyAny>,
    kind: Bound<'py, PyAny>,
    status: Bound<'py, PyAny>,
    frozendict: Bound<'py, PyAny>,
}

impl<'py> Constructors<'py> {
    fn item(&self, node: Element, logiqx: bool) -> PyResult<(Bound<'py, PyAny>, Option<String>)> {
        let py = self.item.py();
        let kwargs = PyDict::new(py);
        let hashes = PyDict::new(py);
        let extra = PyDict::new(py);
        let mut status = String::from("good");
        let mut serial = None;
        let mut size = None;
        // Whether every hash is made of the letter x, repeated to its length.
        let mut masked = true;
        kwargs.set_item(intern!(py, "name"), "")?;
        for (key, value) in node.attributes {
            match key.as_str() {
                "name" => kwargs.set_item(intern!(py, "name"), value)?,
                "size" => size = Some(value),
                "crc" | "md5" | "sha1" | "sha256" => {
                    let value = value.trim_matches(python_space);
                    if !value.is_empty() {
                        let value = value.to_lowercase();
                        let length = match key.as_str() {
                            "crc" => 8,
                            "md5" => 32,
                            "sha1" => 40,
                            _ => 64,
                        };
                        masked &= value.len() == length && value.bytes().all(|c| c == b'x');
                        hashes.set_item(if key == "crc" { "crc32" } else { &key }, value)?;
                    }
                }
                "status" => status = value.to_lowercase(),
                "serial" => {
                    kwargs.set_item(intern!(py, "serial"), &value)?;
                    serial = Some(value);
                }
                _ => extra.set_item(key, value)?,
            }
        }
        if let Some(value) = size {
            // The size can come before the hashes, so placeholders are only known here.
            if logiqx && masked && (value == "-" || (value == "0" && !hashes.is_empty())) {
                hashes.clear();
            } else {
                // Let the Python parser handle unusual sizes and preserve its exact errors.
                let size = value
                    .parse::<u64>()
                    .ok()
                    .filter(|_| value.bytes().all(|c| c.is_ascii_digit()))
                    .ok_or_else(unsupported)?;
                kwargs.set_item(intern!(py, "size"), size)?;
            }
        }
        let status = match status.as_str() {
            "baddump" | "nodump" | "verified" => &status,
            _ => "good",
        };
        kwargs.set_item(intern!(py, "dump_status"), self.status.call1((status,))?)?;
        kwargs.set_item(intern!(py, "kind"), self.kind.call1((node.tag,))?)?;
        kwargs.set_item(intern!(py, "hashes"), self.frozendict.call1((hashes,))?)?;
        kwargs.set_item(intern!(py, "extra"), self.frozendict.call1((extra,))?)?;
        Ok((self.item.call((), Some(&kwargs))?, serial))
    }

    fn entry(&self, entry: Entry, logiqx: bool) -> PyResult<Bound<'py, PyAny>> {
        let py = self.entry.py();
        let kwargs = PyDict::new(py);
        let extra = PyDict::new(py);
        let mut items = Vec::new();
        let mut serials = HashSet::new();
        let mut children: Vec<(String, Vec<Bound<'py, PyAny>>)> = Vec::new();

        kwargs.set_item(intern!(py, "name"), "")?;
        for (key, value) in entry.element.attributes {
            match key.as_str() {
                "name" => kwargs.set_item(intern!(py, "name"), value)?,
                "cloneof" => kwargs.set_item(intern!(py, "parent"), value)?,
                "id" if logiqx => {
                    let identifiers = PyDict::new(py);
                    identifiers.set_item(intern!(py, "id"), value)?;
                    kwargs.set_item(
                        intern!(py, "identifiers"),
                        self.frozendict.call1((identifiers,))?,
                    )?;
                }
                _ => extra.set_item(key, value)?,
            }
        }

        for child in entry.children {
            match child.tag.as_str() {
                "rom" | "disk" | "sample" => {
                    let (item, serial) = self.item(child, logiqx)?;
                    items.push(item);
                    if let Some(serial) = serial.filter(|value| logiqx && !value.is_empty()) {
                        serials.insert(serial);
                    }
                    continue;
                }
                "description" => {}
                "category" if logiqx => {}
                "year" | "manufacturer" | "driver" | "biosset" | "device_ref" | "feature"
                | "softwarelist" => {}
                _ if !logiqx => continue,
                _ => {}
            }
            let text = child.text.trim_matches(python_space);
            if matches!(child.tag.as_str(), "description" | "category")
                && child.attributes.is_empty()
                && !kwargs.contains(&child.tag)?
            {
                kwargs.set_item(child.tag, text)?;
            } else if logiqx || child.tag != "description" {
                let value = if child.attributes.is_empty() {
                    pyo3::types::PyString::new(py, text).into_any()
                } else {
                    let attributes = PyDict::new(py);
                    for (key, value) in child.attributes {
                        attributes.set_item(key, value)?;
                    }
                    if !text.is_empty() {
                        attributes.set_item(intern!(py, "text"), text)?;
                    }
                    self.frozendict.call1((attributes,))?
                };
                if let Some((_, values)) = children.iter_mut().find(|(tag, _)| *tag == child.tag) {
                    values.push(value);
                } else {
                    children.push((child.tag, vec![value]));
                }
            }
        }
        for (key, mut values) in children {
            let value = if values.len() == 1 {
                values.remove(0)
            } else {
                PyTuple::new(py, values)?.into_any()
            };
            extra.set_item(key, value)?;
        }
        if logiqx && entry.element.tag != "game" {
            extra.set_item(intern!(py, "type"), entry.element.tag)?;
        }
        if !serials.is_empty() {
            kwargs.set_item(intern!(py, "serials"), PyFrozenSet::new(py, serials)?)?;
        }
        kwargs.set_item(intern!(py, "items"), PyTuple::new(py, items)?)?;
        kwargs.set_item(intern!(py, "extra"), self.frozendict.call1((extra,))?)?;
        self.entry.call((), Some(&kwargs))
    }
}

#[pyfunction]
#[pyo3(signature = (read, root, prolog, entry_type, item_type, kind_type, status_type, /))]
fn parse_xml<'py>(
    read: Bound<'py, PyAny>,
    root: &str,
    prolog: Py<PyAny>,
    entry_type: Py<PyAny>,
    item_type: Py<PyAny>,
    kind_type: Py<PyAny>,
    status_type: Py<PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    if !matches!(root, "datafile" | "mame") {
        return Err(unsupported());
    }
    let py = read.py();
    let frozendict = py.import("builtins")?.getattr("frozendict")?.unbind();
    let input = Input {
        read: read.unbind(),
        prefix: Some(Vec::new()),
        error: None,
    };
    let mut reader = Reader::from_reader(BufReader::with_capacity(64 * 1024, input));
    let mut objects = Vec::new();
    let result = py.detach(|| {
        parse(&mut reader, root, &prolog, |entries| {
            Python::attach(|py| {
                let constructors = Constructors {
                    entry: entry_type.bind(py).clone(),
                    item: item_type.bind(py).clone(),
                    kind: kind_type.bind(py).clone(),
                    status: status_type.bind(py).clone(),
                    frozendict: frozendict.bind(py).clone(),
                };
                for entry in entries.drain(..) {
                    objects.push(constructors.entry(entry, root == "datafile")?.unbind());
                }
                Ok(())
            })
        })
    });
    if let Some(error) = reader.into_inner().into_inner().error {
        return Err(error);
    }
    result?;
    PyTuple::new(py, objects)
}

#[pymodule(gil_used = false)]
fn _dat(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("DatXMLError", module.py().get_type::<DatXMLError>())?;
    module.add("DatFDATError", module.py().get_type::<fdat::DatFDATError>())?;
    module.add_function(wrap_pyfunction!(fdat::parse_fdat, module)?)?;
    module.add_function(wrap_pyfunction!(parse_xml, module)?)
}
