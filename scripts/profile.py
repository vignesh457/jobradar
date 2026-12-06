"""Decides whether a job fits the resume: role, category, seniority, experience asked, matched skills."""
import os, re, yaml

_HERE = os.path.dirname(os.path.abspath(__file__))
_CFG = yaml.safe_load(open(os.path.join(_HERE, "..", "config", "profile.yaml"), encoding="utf-8"))

_INC = [re.compile(p, re.I) for p in _CFG["include_titles"]]
_EXC = [re.compile(p, re.I) for p in _CFG["exclude_titles"]]
_SENIOR = re.compile(_CFG["senior_titles"], re.I)
_SKILLS = {k: re.compile(v, re.I) for k, v in _CFG["skills"].items()}


def title_matches(title):
    t = (title or "").strip()
    return any(p.search(t) for p in _INC) and not any(p.search(t) for p in _EXC)


def is_senior(title):
    return bool(_SENIOR.search(title or ""))


# Bump when the matching rules change: jobs saved by an older version get re-checked once.
PROFILE_VERSION = 3

_INTERN = re.compile(r"\bintern(ship)?s?\b|\bco-?op\b", re.I)
_ENTRY_TITLE = re.compile(r"\bintern(ship)?s?\b|\bgraduate\b|\bgrad\b|\bfreshers?\b|\btrainee\b|entry[\s-]level|\bjunior\b|\bjr\.?\s|"
                          r"campus|early[\s-]career|university|new[\s-]grad|\bassociate (software|engineer|developer|data|ml|ai)|"
                          r"\b(sde|swe|engineer|developer|programmer)\s*[-–]?\s*(i|1)\b|\blevel\s*1\b|\bl1\b|\bgrade\s*1\b", re.I)


def is_intern(title):
    return bool(_INTERN.search(title or ""))


def is_entry(title, exp_min=None, text=""):
    """Fresher / entry-level: an entry-type title, or the job asks for at most 1 year, or says freshers can apply."""
    if is_senior(title):
        return False
    if _ENTRY_TITLE.search(title or ""):
        return True
    if exp_min is not None and exp_min <= 1:
        return True
    return bool(text and _FRESHER.search(text))


_CATS = [
    ("FDE / Solutions", r"forward[\s-]deployed|\bfde\b|deployment engineer|solutions? engineer|customer engineer|implementation engineer|integration engineer"),
    ("AI / ML", r"\bai\b|\bml\b|machine learning|gen[\s-]?ai|\bllm|applied (ai|ml|scien)|artificial intelligence|deep learning|\bnlp\b|computer vision|agentic|mlops|data scien"),
    ("QA / SDET", r"\bsdet\b|test|\bqa\b|quality"),
    ("Mobile", r"android|\bios\b|mobile|react native|flutter"),
    ("Full stack", r"full[\s-]?stack|\bmern\b|\bmean\b"),
    ("Frontend", r"front[\s-]?end|\bui\b|react|angular|vue|web developer|web engineer"),
    ("DevOps / Cloud", r"devops|\bsre\b|site reliability|cloud|infrastructure|platform engineer|reliability|kubernetes"),
    ("Data engineering", r"data engineer|big data|\betl\b|analytics engineer|data platform"),
    ("Backend", r"back[\s-]?end|\bjava\b|spring|node|golang|\bgo\b|python|\.net|\bapi\b|microservice|distributed|payments|platform"),
]


def category(title):
    t = (title or "").lower()
    for name, rx in _CATS:
        if re.search(rx, t):
            return name
    return "Software engineering"


# ------------------------------------------------------------ experience
_NUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
        "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15}
_N = r"(\d{1,2}(?:\.\d)?|" + "|".join(_NUM) + r")"
_RANGE = re.compile(_N + r"\s*\+?\s*(?:years?|yrs?)?\s*(?:-|–|—|to)\s*" + _N + r"\s*\+?\s*(?:years?|yrs?)", re.I)
_SINGLE = re.compile(r"(?:minimum(?: of)?|min\.?|at least|over|more than)?\s*" + _N +
                     r"\s*(\+|\s*plus)?\s*(?:years?|yrs?)(?!\s*old)", re.I)
_EXP_CTX = re.compile(r"experience|exp\b|work(?:ing)?|professional|industry|hands[\s-]on|background|track record|developing|building", re.I)
_PREFERRED = re.compile(r"prefer|nice[\s-]to[\s-]have|bonus|good to have|desirable|plus\b|ideal(ly)?", re.I)
_FRESHER = re.compile(r"\bfreshers?\b|\bnew grad|\brecent grad|entry[\s-]level|campus hire|0\s*(?:-|to)\s*\d\s*(?:years|yrs)", re.I)


def _num(s):
    s = s.lower()
    return float(_NUM[s]) if s in _NUM else float(s)


def parse_experience(text):
    """Returns (min_years, max_years, snippet); min_years None = not mentioned.

    Recall first: when several requirements are stated, the SMALLEST required minimum is used, and anything
    marked 'preferred / nice to have' is ignored. So '3+ years (5+ preferred)' -> 3, never 5.
    """
    if not text:
        return None, None, None
    text = re.sub(r"\s+", " ", text)
    found = []  # (min, max, snippet, preferred)
    spans = []
    for m in _RANGE.finditer(text):
        ctx = text[max(0, m.start() - 90): m.end() + 90]
        if not _EXP_CTX.search(ctx):
            continue
        lo, hi = _num(m.group(1)), _num(m.group(2))
        if hi > 30 or lo > hi:
            continue
        spans.append((m.start(), m.end()))
        found.append((lo, hi, ctx.strip(), bool(_PREFERRED.search(text[max(0, m.start() - 70): m.start()]))))
    for m in _SINGLE.finditer(text):
        if any(a <= m.start() < b or a < m.end() <= b for a, b in spans):
            continue
        ctx = text[max(0, m.start() - 90): m.end() + 90]
        if not _EXP_CTX.search(ctx):
            continue
        lo = _num(m.group(1))
        if lo > 25 or (lo == 0 and not m.group(2)):
            continue
        found.append((lo, None, ctx.strip(), bool(_PREFERRED.search(text[max(0, m.start() - 70): m.start()]))))
    required = [f for f in found if not f[3]] or found
    if not required:
        if _FRESHER.search(text):
            return 0.0, None, "Mentions freshers / entry level"
        return None, None, None
    lo, hi, snip, _ = min(required, key=lambda f: f[0])
    return lo, hi, snip[:220]


def matched_skills(text):
    if not text:
        return []
    return [k for k, p in _SKILLS.items() if p.search(text)]
