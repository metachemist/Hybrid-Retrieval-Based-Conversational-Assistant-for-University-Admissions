"""
Keyword-based topic classifier for admission queries.

Runs on the normalized query. Normalization fixes spelling only and never
translates, so Roman Urdu cue words ("kitna", "kab", "kaise") are listed
alongside the English ones.

Each topic has strong keywords (weight 2), which on their own say what the
question is about ("fee", "merit", "deadline"), and weak ones (weight 1),
which are only hints ("when", "form", "bs"). A query goes to the topic with
the highest total. Before weights, any keyword counted as much as any other,
so in "merit criteria" the generic "criteria" tied with "merit" and the tie
went to whichever topic was listed first.
"""
import re

STRONG, WEAK = 2, 1

# Order matters only for ties: earlier topics win. The specific topics come
# before the broad catch-alls (application, programs) that weak words like
# "apply" or "bs" pull queries towards.
TOPIC_KEYWORDS: dict[str, dict[str, int]] = {
    "fees": {
        **dict.fromkeys([
            "fee", "fees", "tuition", "voucher", "charges", "prospectus fee",
            "scholarship", "scholarships", "zakat", "financial aid", "self finance",
            "self financed", "self-finance", "self-financed",
        ], STRONG),
        **dict.fromkeys([
            "payment", "cost", "amount", "kitna", "kitni", "kitne", "paisa",
            "paise", "rupee", "rupees", "rs",
        ], WEAK),
    },
    "merit": {
        **dict.fromkeys([
            "merit", "merit list", "cut off", "cutoff", "entry test", "aptitude test",
            "waiting list",
        ], STRONG),
        **dict.fromkeys([
            "result", "selected", "selection", "rank", "position", "test", "pattern",
        ], WEAK),
    },
    "documents": {
        **dict.fromkeys([
            "document", "documents", "certificate", "certificates", "transcript",
            "attested", "domicile", "cnic", "dmc", "dmcs", "docs", "kagaz",
        ], STRONG),
        **dict.fromkeys([
            "photo", "photograph", "photographs", "original", "copy", "copies", "papers",
        ], WEAK),
    },
    "deadlines": {
        **dict.fromkeys([
            "deadline", "last date", "last day", "closing date", "submission date",
            "kab",
        ], STRONG),
        **dict.fromkeys([
            "when", "date", "dates", "schedule", "closing", "expire", "timeline",
        ], WEAK),
    },
    "eligibility": {
        **dict.fromkeys([
            "eligible", "eligibility", "qualify", "qualification", "qualifications",
            "required marks", "minimum marks",
        ], STRONG),
        **dict.fromkeys([
            "criteria", "requirement", "requirements", "marks", "percentage",
            "inter", "intermediate", "matric", "matriculation", "minimum",
            "aggregate", "hssc", "ssc", "o-level", "a-level", "o level", "a level",
        ], WEAK),
    },
    "application": {
        **dict.fromkeys([
            "apply", "application", "how to apply", "registration", "quota",
            "reserved", "reservation",
        ], STRONG),
        **dict.fromkeys([
            "submit", "submission", "form", "online", "portal", "process",
            "procedure", "enroll", "enrollment", "status", "chahiye", "kaise",
        ], WEAK),
    },
    "programs": {
        **dict.fromkeys([
            "programs offered", "programmes offered", "discipline", "disciplines",
        ], STRONG),
        **dict.fromkeys([
            "program", "programs", "programme", "programmes", "course", "courses",
            "department", "departments", "faculty", "bs", "ms", "mba", "bba",
            "bsc", "msc", "degree", "field", "subject", "morning", "evening",
        ], WEAK),
    },
}


# Whole-word / whole-phrase match, compiled once per keyword. Substring
# matching mislabelled queries: "date" fired on "candi**date**", "rs" on
# "cou**rs**es", "inter" on "**inter**net".
_KEYWORD_PATTERNS: dict[str, list[tuple[re.Pattern, int]]] = {
    topic: [(re.compile(r"\b" + re.escape(kw) + r"\b"), weight) for kw, weight in keywords.items()]
    for topic, keywords in TOPIC_KEYWORDS.items()
}


def classify(query: str) -> str:
    """
    Classify a query into one of the topic categories.

    Args:
        query: Normalized query text

    Returns:
        Topic name, or "general" if no keyword matches
    """
    query_lower = query.lower()

    best_topic = "general"
    best_score = 0

    for topic, patterns in _KEYWORD_PATTERNS.items():
        score = sum(weight for pat, weight in patterns if pat.search(query_lower))
        if score > best_score:
            best_score = score
            best_topic = topic

    return best_topic
