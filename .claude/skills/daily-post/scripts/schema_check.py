"""Validate our Buffer GraphQL documents and input objects against Buffer's OFFICIAL schema.   stdlib only.
Two sources of the schema, same checker:
  * from_docs(text)          Buffer's API Reference (developers.buffer.com/llms-full.txt), saved as buffer_schema_snapshot.json
  * from_introspection(data) the LIVE schema, fetched by `daily_post.py validate-schema` inside GitHub Actions (needs the key)
Checks: operation type and fields exist; union fields are only reached through `... on Type`; leaf fields have no sub-selection and object fields do;
variable types exist; input objects (variables) only use fields that exist in the input type.  A guessed name like PostSuccess fails here."""
import json, re

SCALARS = {"String", "Int", "Float", "Boolean", "ID"}


def _tn(t):
    t = t.strip().replace("!", "").replace("[", "").replace("]", "").strip()
    return t


def from_docs(text):
    S = {"types": {}, "Query": {}, "Mutation": {}}; section = None; cur = None; mode = None; kindmap = {"Object Types": "object", "Input Types": "input", "Interfaces": "interface", "Unions": "union", "Enums": "enum", "Scalars": "scalar"}
    start = text.index("## API Reference"); lines = text[start:].split("\n")
    for ln in lines:
        if ln.startswith("### "): section = ln[4:].strip(); cur = None; continue
        if ln.startswith("#### "):
            name = ln[5:].strip(); cur = name; mode = None
            if section in ("Queries", "Mutations"): S[section[:-1] if section == "Mutations" else "Query"][name] = {"returns": None, "args": {}}
            elif section in kindmap: S["types"][name] = {"kind": kindmap[section], "fields": {}, "possible": [], "values": []}
            continue
        if cur is None or section is None: continue
        if ln.startswith("**Returns:**"):
            m = re.search(r"`([^`]+)`", ln)
            if m and section in ("Queries", "Mutations"): S["Query" if section == "Queries" else "Mutation"][cur]["returns"] = _tn(m.group(1))
            continue
        if ln.startswith("**Arguments:**"): mode = "args"; continue
        if ln.startswith("**Fields:**"): mode = "fields"; continue
        if ln.startswith("**Possible types:**"): S["types"][cur]["possible"] = [x.strip() for x in ln.split(":**", 1)[1].split("|")]; continue
        if ln.startswith("**Values:**"): mode = "values"; continue
        m = re.match(r"- `([^`]+)`: `([^`]+)`", ln)
        if m and mode in ("args", "fields"):
            if section in ("Queries", "Mutations"): S["Query" if section == "Queries" else "Mutation"][cur]["args"][m.group(1)] = _tn(m.group(2))
            else: S["types"][cur]["fields"][m.group(1)] = _tn(m.group(2))
        m2 = re.match(r"- `([^`]+)`", ln)
        if m2 and mode == "values" and section == "Enums": S["types"][cur]["values"].append(m2.group(1))
    # interfaces: object types that implement them are listed in the text as "**Implements:** A, B" (not needed for validation)
    return S


def from_introspection(data):
    sch = data["__schema"]; S = {"types": {}, "Query": {}, "Mutation": {}}; ref = lambda t: _tn(_ref(t))
    def _ref(t):
        if t["kind"] in ("NON_NULL", "LIST"): return _ref(t["ofType"])
        return t["name"]
    kind = {"OBJECT": "object", "INPUT_OBJECT": "input", "INTERFACE": "interface", "UNION": "union", "ENUM": "enum", "SCALAR": "scalar"}
    for t in sch["types"]:
        if t["name"].startswith("__"): continue
        S["types"][t["name"]] = {"kind": kind.get(t["kind"], "object"), "fields": {f["name"]: ref(f["type"]) for f in (t.get("fields") or t.get("inputFields") or [])},
                                 "possible": [p["name"] for p in (t.get("possibleTypes") or [])], "values": [e["name"] for e in (t.get("enumValues") or [])]}
    for root, key in ((sch["queryType"]["name"], "Query"), (sch.get("mutationType", {}) and sch["mutationType"]["name"], "Mutation")):
        if root:
            for f in S["types"][root]["fields"]: pass
            for ft in next(t for t in sch["types"] if t["name"] == root)["fields"]: S[key][ft["name"]] = {"returns": ref(ft["type"]), "args": {a["name"]: ref(a["type"]) for a in ft["args"]}}
    return S


# ---------------------------------------------------------------- tiny GraphQL document parser
TOK = re.compile(r'\s*(?:(\.\.\.)|([{}()\[\]:!$=@,])|("(?:[^"\\]|\\.)*")|([A-Za-z_][A-Za-z0-9_]*)|(-?\d+(?:\.\d+)?))')


def tokens(src):
    pos = 0; out = []; src = re.sub(r"#[^\n]*", "", src)
    while pos < len(src):
        if not src[pos:].strip(): break
        m = TOK.match(src, pos)
        if not m: raise ValueError("cannot parse near: " + src[pos:pos + 30])
        pos = m.end(); t = next(g for g in m.groups() if g is not None)
        if t != ",": out.append(t)
    return out


def parse_selection(tk, i):
    """tk[i] == '{'. Returns (list of nodes, next index). node = ('field', name, subselection or None) | ('frag', type, subselection)."""
    assert tk[i] == "{"; i += 1; nodes = []
    while tk[i] != "}":
        if tk[i] == "...":
            i += 1
            if tk[i] == "on": i += 1; ty = tk[i]; i += 1; sub, i = parse_selection(tk, i); nodes.append(("frag", ty, sub))
            else: raise ValueError("named fragments are not supported")
            continue
        name = tk[i]; i += 1
        if i < len(tk) and tk[i] == ":": name = tk[i + 1]; i += 2               # alias
        if tk[i] == "(":                                                        # arguments: skip balanced
            d = 0
            while True:
                if tk[i] == "(": d += 1
                elif tk[i] == ")":
                    d -= 1
                    if d == 0: i += 1; break
                i += 1
        sub = None
        if tk[i] == "{": sub, i = parse_selection(tk, i)
        nodes.append(("field", name, sub))
    return nodes, i + 1


def parse_operation(src):
    tk = tokens(src); op = tk[0]; assert op in ("query", "mutation"); i = 1; vars_ = {}
    if tk[i] not in ("(", "{"): i += 1                                          # operation name
    if tk[i] == "(":
        i += 1
        while tk[i] != ")":
            assert tk[i] == "$"; vname = tk[i + 1]; assert tk[i + 2] == ":"; i += 3; ty = []
            while tk[i] not in ("$", ")"): ty.append(tk[i]); i += 1
            vars_[vname] = _tn("".join(ty))
        i += 1
    sel, _ = parse_selection(tk, i); return op, vars_, sel


def validate(src, S):
    errs = []; op, vars_, sel = parse_operation(src); root = S["Query" if op == "query" else "Mutation"]
    for v, t in vars_.items():
        if t not in S["types"] and t not in SCALARS: errs.append(f"variable ${v}: unknown type {t}")
    def walk(nodes, tname, path):
        t = S["types"].get(tname)
        if t is None: errs.append(f"{path}: unknown type {tname}"); return
        for n in nodes:
            if n[0] == "frag":
                ft = n[1]
                if ft not in S["types"]: errs.append(f"{path}: Unknown type \"{ft}\""); continue
                if t["kind"] == "union" and ft not in t["possible"] and S["types"][ft]["kind"] != "interface": errs.append(f"{path}: {ft} is not a member of union {tname}")
                walk(n[2], ft, f"{path}...on {ft}"); continue
            f = n[1]
            if f == "__typename": continue
            if t["kind"] == "union": errs.append(f"{path}: field {f} selected directly on union {tname} (use ... on Type)"); continue
            if f not in t["fields"]: errs.append(f"{path}: type {tname} has no field {f}"); continue
            ft = t["fields"][f]; ftype = S["types"].get(ft)
            leaf = ft in SCALARS or (ftype and ftype["kind"] in ("scalar", "enum"))
            if leaf and n[2]: errs.append(f"{path}.{f}: leaf type {ft} cannot have a sub-selection")
            if not leaf and not n[2]: errs.append(f"{path}.{f}: object type {ft} needs a sub-selection")
            if n[2]: walk(n[2], ft, f"{path}.{f}")
    for n in sel:
        if n[0] != "field": errs.append("fragment at the root"); continue
        if n[1] not in root: errs.append(f"{op} root has no field {n[1]}"); continue
        rt = root[n[1]]["returns"]; walk(n[2] or [], rt, n[1]) if n[2] else errs.append(f"{n[1]}: needs a sub-selection")
    return errs


def validate_input(value, tname, S, path="input"):
    """An input object (JSON variables) may only use fields that exist on the input type, recursively."""
    errs = []; t = S["types"].get(tname)
    if t is None or t["kind"] != "input":
        return errs
    if not isinstance(value, dict): return errs
    for k, v in value.items():
        if k not in t["fields"]: errs.append(f"{path}: {tname} has no field {k}"); continue
        ft = t["fields"][k]
        if isinstance(v, dict): errs += validate_input(v, ft, S, f"{path}.{k}")
        elif isinstance(v, list):
            for j, it in enumerate(v):
                if isinstance(it, dict): errs += validate_input(it, ft, S, f"{path}.{k}[{j}]")
    return errs
