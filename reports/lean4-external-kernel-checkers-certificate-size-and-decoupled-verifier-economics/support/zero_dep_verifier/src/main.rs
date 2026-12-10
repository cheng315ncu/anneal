#![forbid(unsafe_code)]

//! Minimal zero-dependency Rust CLI (~500 LOC) that parses Lean 4 NDJSON v3.1.0
//! kernel export streams and verifies:
//!   1. Conservative extension: every non-target declaration in E_spec appears
//!      with identical canonical structure in E_proof (preventing homonymous
//!      shadowing, primitive redefinition, and isDefEq statement drift).
//!   2. Statement-origin identity: each target exists in E_proof as a theorem
//!      (never axiom/opaque/def) with identical universe levelParams and exact
//!      canonical syntactic Expr type matching E_spec.
//!   3. Closed transitive axiom & safety closure: traverses Expr.const,
//!      Expr.proj struct names, inductive/ctor/recursor references, and opaque
//!      values; rejects unsafe/partial defs, optional opaque cones, and any
//!      axiom outside the closed allowlist.

use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::env;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::process::ExitCode;
use std::rc::Rc;

// ---------------------------------------------------------------------------
// 1. Minimal RFC 8259 JSON parser (std-only)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq)]
enum Json {
    Null,
    Bool(bool),
    Int(i64),
    Str(String),
    Arr(Vec<Json>),
    Obj(BTreeMap<String, Json>),
}

impl Json {
    fn as_obj(&self) -> Result<&BTreeMap<String, Json>, String> {
        match self {
            Json::Obj(m) => Ok(m),
            _ => Err("expected JSON object".into()),
        }
    }
    fn as_arr(&self) -> Result<&[Json], String> {
        match self {
            Json::Arr(a) => Ok(a),
            _ => Err("expected JSON array".into()),
        }
    }
    fn as_str(&self) -> Result<&str, String> {
        match self {
            Json::Str(s) => Ok(s),
            _ => Err("expected JSON string".into()),
        }
    }
    fn as_usize(&self) -> Result<usize, String> {
        match self {
            Json::Int(n) if *n >= 0 => Ok(*n as usize),
            _ => Err("expected non-negative JSON integer".into()),
        }
    }
    fn as_bool(&self) -> Result<bool, String> {
        match self {
            Json::Bool(b) => Ok(*b),
            _ => Err("expected JSON bool".into()),
        }
    }
    fn get_req<'a>(&'a self, k: &str) -> Result<&'a Json, String> {
        self.as_obj()?
            .get(k)
            .ok_or_else(|| format!("missing key '{k}'"))
    }
}

struct JsonParser<'a> {
    b: &'a [u8],
    i: usize,
}

impl<'a> JsonParser<'a> {
    fn new(s: &'a str) -> Self {
        Self { b: s.as_bytes(), i: 0 }
    }
    fn skip_ws(&mut self) {
        while self.i < self.b.len() && matches!(self.b[self.i], b' ' | b'\t' | b'\r' | b'\n') {
            self.i += 1;
        }
    }
    fn peek(&mut self) -> Option<u8> {
        self.skip_ws();
        self.b.get(self.i).copied()
    }
    fn expect(&mut self, ch: u8) -> Result<(), String> {
        self.skip_ws();
        if self.b.get(self.i) == Some(&ch) {
            self.i += 1;
            Ok(())
        } else {
            Err(format!("expected '{}' at byte {}", ch as char, self.i))
        }
    }
    fn parse_val(&mut self) -> Result<Json, String> {
        match self.peek() {
            Some(b'{') => self.parse_obj(),
            Some(b'[') => self.parse_arr(),
            Some(b'"') => self.parse_str().map(Json::Str),
            Some(b't') => self.parse_lit(b"true", Json::Bool(true)),
            Some(b'f') => self.parse_lit(b"false", Json::Bool(false)),
            Some(b'n') => self.parse_lit(b"null", Json::Null),
            Some(b'-') | Some(b'0'..=b'9') => self.parse_int(),
            other => Err(format!("unexpected token {:?} at byte {}", other, self.i)),
        }
    }
    fn parse_lit(&mut self, lit: &[u8], val: Json) -> Result<Json, String> {
        if self.b[self.i..].starts_with(lit) {
            self.i += lit.len();
            Ok(val)
        } else {
            Err(format!("invalid literal at byte {}", self.i))
        }
    }
    fn parse_int(&mut self) -> Result<Json, String> {
        let start = self.i;
        if self.b.get(self.i) == Some(&b'-') {
            self.i += 1;
        }
        while self.i < self.b.len() && self.b[self.i].is_ascii_digit() {
            self.i += 1;
        }
        let s = std::str::from_utf8(&self.b[start..self.i]).map_err(|e| e.to_string())?;
        // For huge arbitrary-precision ints stored as raw tokens, fall back to string
        match s.parse::<i64>() {
            Ok(n) => Ok(Json::Int(n)),
            Err(_) => Ok(Json::Str(s.to_owned())),
        }
    }
    fn parse_str(&mut self) -> Result<String, String> {
        self.expect(b'"')?;
        let mut out = String::new();
        while self.i < self.b.len() {
            let c = self.b[self.i];
            self.i += 1;
            match c {
                b'"' => return Ok(out),
                b'\\' => {
                    let esc = *self.b.get(self.i).ok_or("unterminated escape")?;
                    self.i += 1;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\x08'),
                        b'f' => out.push('\x0c'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            if self.i + 4 > self.b.len() {
                                return Err("truncated \\u escape".into());
                            }
                            let hex = std::str::from_utf8(&self.b[self.i..self.i + 4])
                                .map_err(|e| e.to_string())?;
                            let code = u16::from_str_radix(hex, 16).map_err(|e| e.to_string())?;
                            self.i += 4;
                            if (0xD800..=0xDBFF).contains(&code)
                                && self.b[self.i..].starts_with(b"\\u")
                                && self.i + 6 <= self.b.len()
                            {
                                let hex2 = std::str::from_utf8(&self.b[self.i + 2..self.i + 6])
                                    .map_err(|e| e.to_string())?;
                                let low =
                                    u16::from_str_radix(hex2, 16).map_err(|e| e.to_string())?;
                                self.i += 6;
                                let cp = 0x10000
                                    + (((code as u32 - 0xD800) << 10) | (low as u32 - 0xDC00));
                                out.push(char::from_u32(cp).ok_or("invalid surrogate")?);
                            } else {
                                out.push(char::from_u32(code as u32).ok_or("invalid unicode")?);
                            }
                        }
                        other => return Err(format!("bad escape \\{}", other as char)),
                    }
                }
                _ if c < 0x80 => out.push(c as char),
                _ => {
                    // Decode UTF-8 multibyte sequence directly from slice
                    let start = self.i - 1;
                    let len = if c & 0xE0 == 0xC0 {
                        2
                    } else if c & 0xF0 == 0xE0 {
                        3
                    } else if c & 0xF8 == 0xF0 {
                        4
                    } else {
                        return Err("invalid utf-8 lead byte".into());
                    };
                    if start + len > self.b.len() {
                        return Err("truncated utf-8 sequence".into());
                    }
                    let s = std::str::from_utf8(&self.b[start..start + len])
                        .map_err(|e| e.to_string())?;
                    out.push_str(s);
                    self.i = start + len;
                }
            }
        }
        Err("unterminated JSON string".into())
    }
    fn parse_arr(&mut self) -> Result<Json, String> {
        self.expect(b'[')?;
        let mut items = Vec::new();
        if self.peek() == Some(b']') {
            self.i += 1;
            return Ok(Json::Arr(items));
        }
        loop {
            items.push(self.parse_val()?);
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(Json::Arr(items));
                }
                _ => return Err(format!("expected ',' or ']' at byte {}", self.i)),
            }
        }
    }
    fn parse_obj(&mut self) -> Result<Json, String> {
        self.expect(b'{')?;
        let mut map = BTreeMap::new();
        if self.peek() == Some(b'}') {
            self.i += 1;
            return Ok(Json::Obj(map));
        }
        loop {
            let k = self.parse_str()?;
            self.expect(b':')?;
            let v = self.parse_val()?;
            map.insert(k, v);
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b'}') => {
                    self.i += 1;
                    return Ok(Json::Obj(map));
                }
                _ => return Err(format!("expected ',' or '}}' at byte {}", self.i)),
            }
        }
    }
}

// ---------------------------------------------------------------------------
// 2. Canonical structural representation of Lean 4 NDJSON v3.1.0 exports
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
enum CanonLevel {
    Zero,
    Succ(Box<CanonLevel>),
    Max(Box<CanonLevel>, Box<CanonLevel>),
    IMax(Box<CanonLevel>, Box<CanonLevel>),
    Param(String),
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum CanonExpr {
    BVar(usize),
    Sort(CanonLevel),
    Const(String, Vec<CanonLevel>),
    App(Rc<CanonExpr>, Rc<CanonExpr>),
    /// Binder display names and BinderInfo are non-semantic in Lean 4's
    /// `Expr.eqv` (macro hygiene hashes binder names per-module/export).
    Lam(Rc<CanonExpr>, Rc<CanonExpr>),
    ForallE(Rc<CanonExpr>, Rc<CanonExpr>),
    LetE(Rc<CanonExpr>, Rc<CanonExpr>, Rc<CanonExpr>),
    Proj(String, usize, Rc<CanonExpr>),
    NatVal(String),
    StrVal(String),
}

impl CanonExpr {
    /// Collect every constant name referenced syntactically, including
    /// `Expr.proj` structure names (closing `proj_trick` style bypasses).
    fn collect_consts(&self, out: &mut BTreeSet<String>) {
        match self {
            CanonExpr::BVar(_) | CanonExpr::Sort(_) | CanonExpr::NatVal(_) | CanonExpr::StrVal(_) => {}
            CanonExpr::Const(n, _) => {
                out.insert(n.clone());
            }
            CanonExpr::App(f, a) => {
                f.collect_consts(out);
                a.collect_consts(out);
            }
            CanonExpr::Lam(ty, body) | CanonExpr::ForallE(ty, body) => {
                ty.collect_consts(out);
                body.collect_consts(out);
            }
            CanonExpr::LetE(ty, val, body) => {
                ty.collect_consts(out);
                val.collect_consts(out);
                body.collect_consts(out);
            }
            CanonExpr::Proj(sname, _, e) => {
                out.insert(sname.clone());
                e.collect_consts(out);
            }
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum DeclKind {
    Axiom,
    Def {
        value: Rc<CanonExpr>,
        safety: String,
    },
    Thm {
        value: Rc<CanonExpr>,
    },
    Opaque {
        value: Rc<CanonExpr>,
        is_unsafe: bool,
    },
    Quot {
        kind: String,
    },
    Inductive {
        num_params: usize,
        num_indices: usize,
        is_rec: bool,
        is_reflexive: bool,
        is_unsafe: bool,
        all: Vec<String>,
        ctors: Vec<String>,
    },
    Ctor {
        induct: String,
        cidx: usize,
        num_params: usize,
        num_fields: usize,
        is_unsafe: bool,
    },
    Rec {
        all: Vec<String>,
        num_params: usize,
        num_indices: usize,
        num_motives: usize,
        num_minors: usize,
        k: bool,
        is_unsafe: bool,
        rules: Vec<(String, usize, Rc<CanonExpr>)>,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct CanonDecl {
    name: String,
    level_params: Vec<String>,
    ty: Rc<CanonExpr>,
    kind: DeclKind,
}

impl CanonDecl {
    fn used_consts(&self) -> BTreeSet<String> {
        let mut s = BTreeSet::new();
        self.ty.collect_consts(&mut s);
        match &self.kind {
            DeclKind::Axiom | DeclKind::Quot { .. } => {}
            DeclKind::Def { value, .. }
            | DeclKind::Thm { value }
            | DeclKind::Opaque { value, .. } => value.collect_consts(&mut s),
            DeclKind::Inductive { all, ctors, .. } => {
                for n in all {
                    s.insert(n.clone());
                }
                for c in ctors {
                    s.insert(c.clone());
                }
            }
            DeclKind::Ctor { induct, .. } => {
                s.insert(induct.clone());
            }
            DeclKind::Rec { all, rules, .. } => {
                for n in all {
                    s.insert(n.clone());
                }
                for (ctor, _, rhs) in rules {
                    s.insert(ctor.clone());
                    rhs.collect_consts(&mut s);
                }
            }
        }
        s
    }
}

struct ExportEnv {
    names: BTreeMap<usize, String>,
    levels: BTreeMap<usize, CanonLevel>,
    exprs: BTreeMap<usize, Rc<CanonExpr>>,
    decls: BTreeMap<String, CanonDecl>,
}

impl ExportEnv {
    fn load(path: &str) -> Result<Self, String> {
        let file = File::open(path).map_err(|e| format!("open {path}: {e}"))?;
        let mut env = Self {
            names: BTreeMap::from([(0, String::new())]),
            levels: BTreeMap::from([(0, CanonLevel::Zero)]),
            exprs: BTreeMap::new(),
            decls: BTreeMap::new(),
        };
        for (line_no, line) in BufReader::new(file).lines().enumerate() {
            let line = line.map_err(|e| format!("{path}:{}: {e}", line_no + 1))?;
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            let val = JsonParser::new(trimmed)
                .parse_val()
                .map_err(|e| format!("{path}:{}: {e}", line_no + 1))?;
            env.ingest(&val)
                .map_err(|e| format!("{path}:{}: {e}", line_no + 1))?;
        }
        Ok(env)
    }

    fn name(&self, idx: usize) -> Result<String, String> {
        self.names
            .get(&idx)
            .cloned()
            .ok_or_else(|| format!("unknown name idx {idx}"))
    }
    fn level(&self, idx: usize) -> Result<CanonLevel, String> {
        self.levels
            .get(&idx)
            .cloned()
            .ok_or_else(|| format!("unknown level idx {idx}"))
    }
    fn expr(&self, idx: usize) -> Result<Rc<CanonExpr>, String> {
        self.exprs
            .get(&idx)
            .cloned()
            .ok_or_else(|| format!("unknown expr idx {idx}"))
    }
    fn names_arr(&self, v: &Json) -> Result<Vec<String>, String> {
        v.as_arr()?
            .iter()
            .map(|x| self.name(x.as_usize()?))
            .collect()
    }
    fn levels_arr(&self, v: &Json) -> Result<Vec<CanonLevel>, String> {
        v.as_arr()?
            .iter()
            .map(|x| self.level(x.as_usize()?))
            .collect()
    }

    fn ingest(&mut self, v: &Json) -> Result<(), String> {
        let obj = v.as_obj()?;
        if obj.contains_key("meta") {
            return Ok(());
        }
        if let Some(idx_v) = obj.get("in") {
            let idx = idx_v.as_usize()?;
            let full = if let Some(s) = obj.get("str") {
                let pre = self.name(s.get_req("pre")?.as_usize()?)?;
                let seg = s.get_req("str")?.as_str()?;
                if pre.is_empty() { seg.to_owned() } else { format!("{pre}.{seg}") }
            } else if let Some(n) = obj.get("num") {
                let pre = self.name(n.get_req("pre")?.as_usize()?)?;
                let num = n.get_req("i")?.as_usize()?;
                if pre.is_empty() { num.to_string() } else { format!("{pre}.{num}") }
            } else {
                return Err("unknown name record".into());
            };
            self.names.insert(idx, full);
            return Ok(());
        }
        if let Some(idx_v) = obj.get("il") {
            let idx = idx_v.as_usize()?;
            let lv = if let Some(s) = obj.get("succ") {
                CanonLevel::Succ(Box::new(self.level(s.as_usize()?)?))
            } else if let Some(m) = obj.get("max") {
                let a = m.as_arr()?;
                CanonLevel::Max(
                    Box::new(self.level(a[0].as_usize()?)?),
                    Box::new(self.level(a[1].as_usize()?)?),
                )
            } else if let Some(m) = obj.get("imax") {
                let a = m.as_arr()?;
                CanonLevel::IMax(
                    Box::new(self.level(a[0].as_usize()?)?),
                    Box::new(self.level(a[1].as_usize()?)?),
                )
            } else if let Some(p) = obj.get("param") {
                CanonLevel::Param(self.name(p.as_usize()?)?)
            } else {
                return Err("unknown level record".into());
            };
            self.levels.insert(idx, lv);
            return Ok(());
        }
        if let Some(idx_v) = obj.get("ie") {
            let idx = idx_v.as_usize()?;
            let ex = if let Some(b) = obj.get("bvar") {
                Rc::new(CanonExpr::BVar(b.as_usize()?))
            } else if let Some(s) = obj.get("sort") {
                Rc::new(CanonExpr::Sort(self.level(s.as_usize()?)?))
            } else if let Some(c) = obj.get("const") {
                Rc::new(CanonExpr::Const(
                    self.name(c.get_req("name")?.as_usize()?)?,
                    self.levels_arr(c.get_req("us")?)?,
                ))
            } else if let Some(a) = obj.get("app") {
                Rc::new(CanonExpr::App(
                    self.expr(a.get_req("fn")?.as_usize()?)?,
                    self.expr(a.get_req("arg")?.as_usize()?)?,
                ))
            } else if let Some(l) = obj.get("lam") {
                Rc::new(CanonExpr::Lam(
                    self.expr(l.get_req("type")?.as_usize()?)?,
                    self.expr(l.get_req("body")?.as_usize()?)?,
                ))
            } else if let Some(f) = obj.get("forallE") {
                Rc::new(CanonExpr::ForallE(
                    self.expr(f.get_req("type")?.as_usize()?)?,
                    self.expr(f.get_req("body")?.as_usize()?)?,
                ))
            } else if let Some(l) = obj.get("letE") {
                Rc::new(CanonExpr::LetE(
                    self.expr(l.get_req("type")?.as_usize()?)?,
                    self.expr(l.get_req("value")?.as_usize()?)?,
                    self.expr(l.get_req("body")?.as_usize()?)?,
                ))
            } else if let Some(p) = obj.get("proj") {
                Rc::new(CanonExpr::Proj(
                    self.name(p.get_req("typeName")?.as_usize()?)?,
                    p.get_req("idx")?.as_usize()?,
                    self.expr(p.get_req("struct")?.as_usize()?)?,
                ))
            } else if let Some(n) = obj.get("natVal") {
                let s = match n {
                    Json::Str(s) => s.clone(),
                    Json::Int(k) => k.to_string(),
                    _ => return Err("natVal must be int or string".into()),
                };
                Rc::new(CanonExpr::NatVal(s))
            } else if let Some(s) = obj.get("strVal") {
                Rc::new(CanonExpr::StrVal(s.as_str()?.to_owned()))
            } else if let Some(m) = obj.get("mdata") {
                // Metadata is erased for kernel identity
                self.expr(m.get_req("expr")?.as_usize()?)?
            } else {
                return Err("unknown expr record".into());
            };
            self.exprs.insert(idx, ex);
            return Ok(());
        }
        if let Some(a) = obj.get("axiom") {
            if a.get_req("isUnsafe")?.as_bool()? {
                return Err("unsafe axiom in export stream".into());
            }
            let name = self.name(a.get_req("name")?.as_usize()?)?;
            let decl = CanonDecl {
                name: name.clone(),
                level_params: self.names_arr(a.get_req("levelParams")?)?,
                ty: self.expr(a.get_req("type")?.as_usize()?)?,
                kind: DeclKind::Axiom,
            };
            self.insert_unique(name, decl)?;
        } else if let Some(d) = obj.get("def") {
            let name = self.name(d.get_req("name")?.as_usize()?)?;
            let decl = CanonDecl {
                name: name.clone(),
                level_params: self.names_arr(d.get_req("levelParams")?)?,
                ty: self.expr(d.get_req("type")?.as_usize()?)?,
                kind: DeclKind::Def {
                    value: self.expr(d.get_req("value")?.as_usize()?)?,
                    safety: d.get_req("safety")?.as_str()?.to_owned(),
                },
            };
            self.insert_unique(name, decl)?;
        } else if let Some(t) = obj.get("thm") {
            let name = self.name(t.get_req("name")?.as_usize()?)?;
            let decl = CanonDecl {
                name: name.clone(),
                level_params: self.names_arr(t.get_req("levelParams")?)?,
                ty: self.expr(t.get_req("type")?.as_usize()?)?,
                kind: DeclKind::Thm {
                    value: self.expr(t.get_req("value")?.as_usize()?)?,
                },
            };
            self.insert_unique(name, decl)?;
        } else if let Some(o) = obj.get("opaque") {
            let name = self.name(o.get_req("name")?.as_usize()?)?;
            let decl = CanonDecl {
                name: name.clone(),
                level_params: self.names_arr(o.get_req("levelParams")?)?,
                ty: self.expr(o.get_req("type")?.as_usize()?)?,
                kind: DeclKind::Opaque {
                    value: self.expr(o.get_req("value")?.as_usize()?)?,
                    is_unsafe: o.get_req("isUnsafe")?.as_bool()?,
                },
            };
            self.insert_unique(name, decl)?;
        } else if let Some(q) = obj.get("quot") {
            let name = self.name(q.get_req("name")?.as_usize()?)?;
            let decl = CanonDecl {
                name: name.clone(),
                level_params: self.names_arr(q.get_req("levelParams")?)?,
                ty: self.expr(q.get_req("type")?.as_usize()?)?,
                kind: DeclKind::Quot {
                    kind: q.get_req("kind")?.as_str()?.to_owned(),
                },
            };
            self.insert_unique(name, decl)?;
        } else if let Some(ind) = obj.get("inductive") {
            for t in ind.get_req("types")?.as_arr()? {
                let name = self.name(t.get_req("name")?.as_usize()?)?;
                let decl = CanonDecl {
                    name: name.clone(),
                    level_params: self.names_arr(t.get_req("levelParams")?)?,
                    ty: self.expr(t.get_req("type")?.as_usize()?)?,
                    kind: DeclKind::Inductive {
                        num_params: t.get_req("numParams")?.as_usize()?,
                        num_indices: t.get_req("numIndices")?.as_usize()?,
                        is_rec: t.get_req("isRec")?.as_bool()?,
                        is_reflexive: t.get_req("isReflexive")?.as_bool()?,
                        is_unsafe: t.get_req("isUnsafe")?.as_bool()?,
                        all: self.names_arr(t.get_req("all")?)?,
                        ctors: self.names_arr(t.get_req("ctors")?)?,
                    },
                };
                self.insert_unique(name, decl)?;
            }
            for c in ind.get_req("ctors")?.as_arr()? {
                let name = self.name(c.get_req("name")?.as_usize()?)?;
                let decl = CanonDecl {
                    name: name.clone(),
                    level_params: self.names_arr(c.get_req("levelParams")?)?,
                    ty: self.expr(c.get_req("type")?.as_usize()?)?,
                    kind: DeclKind::Ctor {
                        induct: self.name(c.get_req("induct")?.as_usize()?)?,
                        cidx: c.get_req("cidx")?.as_usize()?,
                        num_params: c.get_req("numParams")?.as_usize()?,
                        num_fields: c.get_req("numFields")?.as_usize()?,
                        is_unsafe: c.get_req("isUnsafe")?.as_bool()?,
                    },
                };
                self.insert_unique(name, decl)?;
            }
            for r in ind.get_req("recs")?.as_arr()? {
                let name = self.name(r.get_req("name")?.as_usize()?)?;
                let mut rules = Vec::new();
                for ru in r.get_req("rules")?.as_arr()? {
                    rules.push((
                        self.name(ru.get_req("ctor")?.as_usize()?)?,
                        ru.get_req("nfields")?.as_usize()?,
                        self.expr(ru.get_req("rhs")?.as_usize()?)?,
                    ));
                }
                let decl = CanonDecl {
                    name: name.clone(),
                    level_params: self.names_arr(r.get_req("levelParams")?)?,
                    ty: self.expr(r.get_req("type")?.as_usize()?)?,
                    kind: DeclKind::Rec {
                        all: self.names_arr(r.get_req("all")?)?,
                        num_params: r.get_req("numParams")?.as_usize()?,
                        num_indices: r.get_req("numIndices")?.as_usize()?,
                        num_motives: r.get_req("numMotives")?.as_usize()?,
                        num_minors: r.get_req("numMinors")?.as_usize()?,
                        k: r.get_req("k")?.as_bool()?,
                        is_unsafe: r.get_req("isUnsafe")?.as_bool()?,
                        rules,
                    },
                };
                self.insert_unique(name, decl)?;
            }
        }
        Ok(())
    }

    fn insert_unique(&mut self, name: String, decl: CanonDecl) -> Result<(), String> {
        if self.decls.insert(name.clone(), decl).is_some() {
            return Err(format!("duplicate declaration in export stream: '{name}'"));
        }
        Ok(())
    }
}

// ---------------------------------------------------------------------------
// 3. Conservative-extension, statement-origin, & transitive-axiom verification
// ---------------------------------------------------------------------------

fn verify(
    spec: &ExportEnv,
    proof: &ExportEnv,
    targets: &[String],
    allowed_axioms: &BTreeSet<String>,
    forbid_opaque: bool,
) -> Result<(usize, Vec<String>), String> {
    let target_set: BTreeSet<&str> = targets.iter().map(String::as_str).collect();

    // (1) Compute the exact trusted specification closure:
    //     Dom_spec(T, P) = Closure_{E_spec}(⋃_{t ∈ T} Consts(E_spec[t].type) ∪ P_kernel)
    //     Note: target stub bodies (e.g. `sorryAx` in a `sorry`-stubbed challenge)
    //     are intentionally excluded from the conservative-extension domain.
    let mut spec_queue: VecDeque<String> = VecDeque::new();
    for tgt in targets {
        let sdecl = spec
            .decls
            .get(tgt)
            .ok_or_else(|| format!("target '{tgt}' not found in E_spec"))?;
        let mut tconsts = BTreeSet::new();
        sdecl.ty.collect_consts(&mut tconsts);
        for c in tconsts {
            spec_queue.push_back(c);
        }
    }
    // Include all kernel-accelerated primitive roots present in E_spec
    for name in spec.decls.keys() {
        if !target_set.contains(name.as_str()) && name != "sorryAx" {
            spec_queue.push_back(name.clone());
        }
    }
    let mut spec_checked = BTreeSet::new();
    while let Some(name) = spec_queue.pop_front() {
        if !spec_checked.insert(name.clone()) || target_set.contains(name.as_str()) {
            continue;
        }
        let sdecl = spec
            .decls
            .get(&name)
            .ok_or_else(|| format!("dangling constant '{name}' in E_spec"))?;
        let pdecl = proof
            .decls
            .get(&name)
            .ok_or_else(|| format!("conservative-extension violation: missing '{name}'"))?;
        if sdecl != pdecl {
            return Err(format!(
                "conservative-extension violation: declaration '{name}' differs between E_spec and E_proof"
            ));
        }
        for dep in sdecl.used_consts() {
            if !spec_checked.contains(&dep) {
                spec_queue.push_back(dep);
            }
        }
    }

    // (2) Exact statement-origin identity for every target theorem
    let mut queue = VecDeque::new();
    for tgt in targets {
        let sdecl = spec
            .decls
            .get(tgt)
            .ok_or_else(|| format!("target '{tgt}' not found in E_spec"))?;
        let pdecl = proof
            .decls
            .get(tgt)
            .ok_or_else(|| format!("target '{tgt}' not found in E_proof"))?;
        if !matches!(pdecl.kind, DeclKind::Thm { .. }) {
            return Err(format!(
                "statement-origin violation: target '{tgt}' in E_proof is not a theorem (thmInfo)"
            ));
        }
        if sdecl.level_params != pdecl.level_params {
            return Err(format!(
                "statement-origin violation: target '{tgt}' universe levelParams mismatch"
            ));
        }
        if sdecl.ty != pdecl.ty {
            return Err(format!(
                "statement-origin violation: target '{tgt}' syntactic Expr type mismatch"
            ));
        }
        queue.push_back(tgt.clone());
    }

    // (3) Transitive dependency, safety, opaque-cone, and closed axiom check
    let mut visited = BTreeSet::new();
    let mut used_axioms = BTreeSet::new();
    while let Some(name) = queue.pop_front() {
        if !visited.insert(name.clone()) {
            continue;
        }
        let decl = proof
            .decls
            .get(&name)
            .ok_or_else(|| format!("dangling constant reference '{name}' in E_proof"))?;
        match &decl.kind {
            DeclKind::Axiom => {
                if !allowed_axioms.contains(&name) {
                    return Err(format!("unpermitted axiom in transitive cone: '{name}'"));
                }
                used_axioms.insert(name.clone());
            }
            DeclKind::Def { safety, .. } if safety != "safe" => {
                return Err(format!("non-safe definition '{name}' (safety={safety})"));
            }
            DeclKind::Opaque { is_unsafe, .. } => {
                if *is_unsafe || forbid_opaque {
                    return Err(format!("forbidden opaque declaration in proof cone: '{name}'"));
                }
            }
            DeclKind::Inductive { is_unsafe: true, .. }
            | DeclKind::Ctor { is_unsafe: true, .. }
            | DeclKind::Rec { is_unsafe: true, .. } => {
                return Err(format!("unsafe inductive/ctor/rec in proof cone: '{name}'"));
            }
            _ => {}
        }
        for dep in decl.used_consts() {
            if !visited.contains(&dep) {
                queue.push_back(dep);
            }
        }
    }

    Ok((visited.len(), used_axioms.into_iter().collect()))
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let (mut spec_p, mut proof_p) = (None, None);
    let mut targets = Vec::new();
    let mut allowed = BTreeSet::from([
        "propext".to_owned(),
        "Classical.choice".to_owned(),
        "Quot.sound".to_owned(),
    ]);
    let mut forbid_opaque = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--spec" => { i += 1; spec_p = args.get(i).cloned(); }
            "--proof" => { i += 1; proof_p = args.get(i).cloned(); }
            "--target" => { i += 1; if let Some(t) = args.get(i) { targets.push(t.clone()); } }
            "--allow-axiom" => { i += 1; if let Some(a) = args.get(i) { allowed.insert(a.clone()); } }
            "--forbid-opaque" => forbid_opaque = true,
            _ => {
                eprintln!("unknown argument: {}", args[i]);
                return ExitCode::from(2);
            }
        }
        i += 1;
    }
    let (Some(spec_p), Some(proof_p)) = (spec_p, proof_p) else {
        eprintln!("usage: zero_dep_verifier --spec <spec.ndjson> --proof <proof.ndjson> --target <Name>...");
        return ExitCode::from(2);
    };
    let spec = match ExportEnv::load(&spec_p) {
        Ok(e) => e,
        Err(e) => { println!("{{\"ok\":false,\"error\":{:?}}}", e); return ExitCode::FAILURE; }
    };
    let proof = match ExportEnv::load(&proof_p) {
        Ok(e) => e,
        Err(e) => { println!("{{\"ok\":false,\"error\":{:?}}}", e); return ExitCode::FAILURE; }
    };
    match verify(&spec, &proof, &targets, &allowed, forbid_opaque) {
        Ok((reachable, axioms)) => {
            println!(
                "{{\"ok\":true,\"spec_decls\":{},\"proof_decls\":{},\"reachable_decls\":{},\"axioms\":{:?}}}",
                spec.decls.len(), proof.decls.len(), reachable, axioms
            );
            ExitCode::SUCCESS
        }
        Err(e) => {
            println!("{{\"ok\":false,\"error\":{:?}}}", e);
            ExitCode::FAILURE
        }
    }
}
