"""Deterministic local expression language (reference/docs/Expression_Language.md).

check(source, names) validates syntax, names and arity. run(source, bindings) evaluates.
Both raise ExprError. No host access, assignments or custom functions exist.
"""
import json
import math
import re

MAX_SOURCE = 4096
MAX_TOKENS = 1024
MAX_PARSE_DEPTH = 64
MAX_EVAL_DEPTH = 128
MAX_WORK = 200000
RESERVED = {"__proto__", "constructor", "prototype"}
FUNCS = {"min": (1, None), "max": (1, None), "sum": (1, 1), "abs": (1, 1), "round": (1, 2), "len": (1, 1),
         "lower": (1, 1), "upper": (1, 1), "contains": (2, 2), "startsWith": (2, 2), "concat": (1, None),
         "port": (1, 1)}


class ExprError(ValueError):
    pass


TOKEN = re.compile(r"""\s*(?:
 (?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
|(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
|(?P<op>===|!==|==|!=|<=|>=|&&|\|\||[-+*/%<>!?:.,()\[\]{}])
|(?P<name>[A-Za-z_][A-Za-z0-9_]*)
)""", re.X)


def tokenize(src):
    if not isinstance(src, str):
        raise ExprError("expression must be text")
    if len(src.encode("utf-16-le")) // 2 > MAX_SOURCE:
        raise ExprError("expression too long")
    pos, out = 0, []
    while pos < len(src):
        if src[pos:].strip() == "":
            break
        m = TOKEN.match(src, pos)
        if not m or m.end() == pos:
            raise ExprError(f"unexpected character at {pos}")
        pos = m.end()
        kind = m.lastgroup
        text = m.group(kind)
        if kind == "str":
            body = text[1:-1]
            if text[0] == "'":
                body = body.replace("\\'", "'").replace('"', '\\"')
            try:
                text = json.loads('"' + body + '"')
            except json.JSONDecodeError:
                raise ExprError("invalid string escape")
        elif kind == "num":
            text = float(text) if any(c in text for c in ".eE") else int(text)
            if isinstance(text, float) and not math.isfinite(text):
                raise ExprError("nonfinite number")
        out.append((kind, text))
        if len(out) > MAX_TOKENS:
            raise ExprError("too many tokens")
    out.append(("end", None))
    return out


class Parser:
    def __init__(self, src):
        self.t = tokenize(src)
        self.i = 0
        self.depth = 0

    def peek(self, *ops):
        k, v = self.t[self.i]
        return k == "op" and v in ops

    def take(self, op=None):
        k, v = self.t[self.i]
        if op is not None and not (k == "op" and v == op):
            raise ExprError(f"expected {op!r}")
        self.i += 1
        return k, v

    def parse(self):
        node = self.cond()
        if self.t[self.i][0] != "end":
            raise ExprError("unexpected trailing input")
        return node

    def nest(self):
        self.depth += 1
        if self.depth > MAX_PARSE_DEPTH:
            raise ExprError("expression nested too deeply")

    def cond(self):
        self.nest()
        test = self.lor()
        if self.peek("?"):
            self.take("?")
            a = self.cond()
            self.take(":")
            b = self.cond()
            test = ("cond", test, a, b)
        self.depth -= 1
        return test

    def binary(self, nxt, ops):
        left = nxt()
        while self.peek(*ops):
            op = self.take()[1]
            left = ("bin", {"==": "===", "!=": "!=="}.get(op, op), left, nxt())
        return left

    def lor(self):
        return self.binary(self.land, ("||",))

    def land(self):
        return self.binary(self.eq, ("&&",))

    def eq(self):
        return self.binary(self.order, ("===", "!==", "==", "!="))

    def order(self):
        return self.binary(self.add, ("<", "<=", ">", ">="))

    def add(self):
        return self.binary(self.mul, ("+", "-"))

    def mul(self):
        return self.binary(self.unary, ("*", "/", "%"))

    def unary(self):
        if self.peek("!", "-"):
            op = self.take()[1]
            self.nest()
            node = ("un", op, self.unary())
            self.depth -= 1
            return node
        return self.postfix()

    def postfix(self):
        node = self.primary()
        while self.peek(".", "["):
            if self.take()[1] == ".":
                k, v = self.take()
                if k != "name":
                    raise ExprError("expected field name")
                if v in RESERVED:
                    raise ExprError("reserved name")
                node = ("get", node, ("lit", v))
            else:
                key = self.cond()
                self.take("]")
                node = ("get", node, key)
        return node

    def primary(self):
        k, v = self.take()
        if k in ("num", "str"):
            return ("lit", v)
        if k == "name":
            if v in ("true", "false", "null"):
                return ("lit", {"true": True, "false": False, "null": None}[v])
            if v in RESERVED:
                raise ExprError("reserved name")
            if self.peek("(") and v in FUNCS:
                self.take("(")
                args = []
                if not self.peek(")"):
                    args.append(self.cond())
                    while self.peek(","):
                        self.take(",")
                        args.append(self.cond())
                self.take(")")
                lo, hi = FUNCS[v]
                if len(args) < lo or (hi is not None and len(args) > hi):
                    raise ExprError(f"wrong number of arguments for {v}")
                if v == "port":
                    if args[0][0] != "lit" or not isinstance(args[0][1], str):
                        raise ExprError("port() needs a literal name")
                    return ("name", args[0][1])
                return ("call", v, args)
            return ("name", v)
        if k == "op" and v == "(":
            node = self.cond()
            self.take(")")
            return node
        if k == "op" and v == "[":
            items = []
            if not self.peek("]"):
                items.append(self.cond())
                while self.peek(","):
                    self.take(",")
                    items.append(self.cond())
            self.take("]")
            return ("list", items)
        if k == "op" and v == "{":
            fields, seen = [], set()
            if not self.peek("}"):
                while True:
                    fk, fv = self.take()
                    if fk not in ("name", "str"):
                        raise ExprError("expected record key")
                    if fv in RESERVED or fv in seen:
                        raise ExprError("duplicate or reserved key")
                    seen.add(fv)
                    self.take(":")
                    fields.append((fv, self.cond()))
                    if not self.peek(","):
                        break
                    self.take(",")
            self.take("}")
            return ("rec", fields)
        raise ExprError("unexpected token")


def names_of(node, acc=None):
    acc = set() if acc is None else acc
    if node[0] == "name":
        acc.add(node[1])
    for part in node[1:]:
        if isinstance(part, tuple):
            names_of(part, acc)
        elif isinstance(part, list):
            for p in part:
                if isinstance(p, tuple) and len(p) == 2 and isinstance(p[0], str) and isinstance(p[1], tuple):
                    names_of(p[1], acc)
                elif isinstance(p, tuple):
                    names_of(p, acc)
    return acc


def check(source, names):
    tree = Parser(source).parse()
    unknown = sorted(names_of(tree) - set(names))
    if unknown:
        raise ExprError("unknown name " + unknown[0])
    return tree


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _eq(a, b):
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if _num(a) and _num(b):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_eq(a[k], b[k]) for k in a)
    return a == b


def _norm(v):
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ExprError("nonfinite number")
        if v.is_integer() and abs(v) < 2 ** 53:
            return int(v)
    return v


def _round(x, d=0):
    if not _num(x) or not (isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 12):
        raise ExprError("round needs a number and 0..12 digits")
    f = 10 ** d
    return _norm(math.floor(x * f + 0.5) / f)


class Runner:
    def __init__(self, bindings):
        self.b = bindings
        self.work = 0

    def ev(self, n, depth=0):
        self.work += 1
        if depth > MAX_EVAL_DEPTH or self.work > MAX_WORK:
            raise ExprError("expression work limit")
        t = n[0]
        if t == "lit":
            return n[1]
        if t == "name":
            if n[1] not in self.b:
                raise ExprError("unbound name " + n[1])
            return self.b[n[1]]
        if t == "list":
            return [self.ev(x, depth + 1) for x in n[1]]
        if t == "rec":
            return {k: self.ev(v, depth + 1) for k, v in n[1]}
        if t == "get":
            base, key = self.ev(n[1], depth + 1), self.ev(n[2], depth + 1)
            if isinstance(base, dict) and isinstance(key, str):
                if key not in base:
                    raise ExprError("missing field " + key)
                return base[key]
            if isinstance(base, list) and isinstance(key, int) and not isinstance(key, bool):
                if not 0 <= key < len(base):
                    raise ExprError("index out of range")
                return base[key]
            raise ExprError("invalid selection")
        if t == "un":
            v = self.ev(n[2], depth + 1)
            if n[1] == "!":
                if type(v) is not bool:
                    raise ExprError("! needs a Boolean")
                return not v
            if not _num(v):
                raise ExprError("- needs a number")
            return _norm(-v)
        if t == "cond":
            test = self.ev(n[1], depth + 1)
            if type(test) is not bool:
                raise ExprError("condition must be Boolean")
            return self.ev(n[2] if test else n[3], depth + 1)
        if t == "bin":
            op = n[1]
            if op in ("&&", "||"):
                a = self.ev(n[2], depth + 1)
                if type(a) is not bool:
                    raise ExprError(op + " needs Booleans")
                if (op == "&&" and not a) or (op == "||" and a):
                    return a
                b = self.ev(n[3], depth + 1)
                if type(b) is not bool:
                    raise ExprError(op + " needs Booleans")
                return b
            a, b = self.ev(n[2], depth + 1), self.ev(n[3], depth + 1)
            if op == "===":
                return _eq(a, b)
            if op == "!==":
                return not _eq(a, b)
            if op == "+" and isinstance(a, str) and isinstance(b, str):
                return a + b
            if not (_num(a) and _num(b)):
                raise ExprError(op + " needs numbers")
            if op == "+":
                return _norm(a + b)
            if op == "-":
                return _norm(a - b)
            if op == "*":
                return _norm(a * b)
            if op in ("/", "%"):
                if b == 0:
                    raise ExprError("division by zero")
                if op == "/":
                    return _norm(a / b)
                return _norm(math.fmod(a, b))
            return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
        if t == "call":
            args = [self.ev(a, depth + 1) for a in n[2]]
            return self.call(n[1], args)
        raise ExprError("bad node")

    def call(self, f, args):
        if f in ("min", "max", "sum"):
            vals = args[0] if len(args) == 1 and isinstance(args[0], list) else args
            if f == "sum" and not isinstance(args[0], list):
                raise ExprError("sum needs a list")
            if not all(_num(v) for v in vals):
                raise ExprError(f + " needs numbers")
            if f == "sum":
                return _norm(sum(vals))
            if not vals:
                raise ExprError(f + " needs a nonempty list")
            return (min if f == "min" else max)(vals)
        if f == "abs":
            if not _num(args[0]):
                raise ExprError("abs needs a number")
            return abs(args[0])
        if f == "round":
            return _round(*args)
        if f == "len":
            v = args[0]
            if isinstance(v, (str, list, dict)):
                return len(v)
            raise ExprError("len needs text, list or record")
        if f in ("lower", "upper"):
            if not isinstance(args[0], str):
                raise ExprError(f + " needs text")
            return args[0].lower() if f == "lower" else args[0].upper()
        if f == "startsWith":
            if not (isinstance(args[0], str) and isinstance(args[1], str)):
                raise ExprError("startsWith needs text")
            return args[0].startswith(args[1])
        if f == "contains":
            h, x = args
            if isinstance(h, str) and isinstance(x, str):
                return x in h
            if isinstance(h, list):
                return any(_eq(i, x) for i in h)
            if isinstance(h, dict) and isinstance(x, str):
                return x in h
            raise ExprError("invalid contains arguments")
        if f == "concat":
            if all(isinstance(a, list) for a in args):
                return [x for a in args for x in a]
            if any(isinstance(a, (list, dict)) for a in args):
                raise ExprError("concat mixes lists and scalars")
            return "".join(_text(a) for a in args)
        raise ExprError("unknown function")


def _text(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def run(source, bindings):
    tree = source if isinstance(source, tuple) else Parser(source).parse()
    result = Runner(bindings).ev(tree)
    return json.loads(json.dumps(result))
