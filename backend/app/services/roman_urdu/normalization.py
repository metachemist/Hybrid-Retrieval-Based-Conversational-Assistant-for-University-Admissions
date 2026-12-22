"""
Roman Urdu Normalization Module

Normalizes Roman Urdu text by:
- Undoing elongation (a letter repeated 3+ times: "kyaaa" -> "kyaa" -> "kya")
- Correcting common spelling variations (SPELLING_VARIANTS)
- Optionally translating known words to English (WORD_MAPPINGS)

Doubled letters are never collapsed: they are ordinary spelling ("fee",
"school", "zaroori").
"""
import re


class RomanUrduNormalizer:
    """
    Normalizes Roman Urdu text to standard spelling.
    """

    # Misspellings and spelling variants -> one canonical spelling. Applied
    # whatever use_translation says: this is spelling normalization, so the
    # target stays in the language it was written in (kyaa -> kya, not
    # "what"). Only unambiguous forms; never a real English word, because
    # mixed queries run through here too.
    SPELLING_VARIANTS = {
        # English domain words, misspelt
        'admisn': 'admission',
        'admn': 'admission',
        'addmission': 'admission',
        'admisison': 'admission',
        'documentz': 'documents',
        'documnet': 'document',
        'documnets': 'documents',
        'fii': 'fee',
        'fe': 'fee',
        'forme': 'form',
        'formm': 'form',
        'dat': 'date',
        'laast': 'last',
        'digree': 'degree',
        'cours': 'course',
        'qualifiction': 'qualification',
        'marit': 'merit',
        'proces': 'process',
        # Roman Urdu spelling variants
        'kyaa': 'kya',
        'kese': 'kaise',
        'kesay': 'kaise',
        'hy': 'hai',
        'hein': 'hain',
        'lekun': 'lekin',
        'chaiye': 'chahiye',
        'chiye': 'chahiye',
        'zarori': 'zaroori',
        'zaruri': 'zaroori',
    }

    # Roman Urdu -> English. Applied only with use_translation=True; the app
    # runs without it (queries are never machine-translated before retrieval).
    WORD_MAPPINGS = {
        # University related
        'kull': 'university',
        'kul': 'university',
        'varsity': 'university',

        # Admission related
        'admisn': 'admission',
        'admn': 'admission',
        'addmission': 'admission',
        'admisison': 'admission',

        # Document related
        'documentz': 'documents',
        'documnet': 'document',
        'documnets': 'documents',

        # Fee related
        'fii': 'fee',
        'fe': 'fee',

        # Form related
        'forme': 'form',
        'formm': 'form',

        # Date/Time related
        'dat': 'date',
        'deed': 'date',
        'laast': 'last',

        # Question words (unambiguous Roman Urdu only)
        'kya': 'what',
        'kyaa': 'what',
        'kaise': 'how',
        'kese': 'how',
        'kesay': 'how',
        'kahan': 'where',
        'kab': 'when',
        'kyun': 'why',
        'kaun': 'who',
        'kon': 'who',

        # Verbs
        'hy': 'is',
        'hoga': 'will be',
        'honge': 'will be',
        'hain': 'are',
        'hein': 'are',

        # Possessives
        'mera': 'my',
        'meri': 'my',
        'tera': 'your',
        'teri': 'your',
        'uska': 'his/her',
        'uski': 'his/her',
        'hamara': 'our',
        'hamari': 'our',
        'unka': 'their',
        'unki': 'their',

        # Conjunctions (unambiguous only — 'or', 'to', 'par' omitted)
        'aur': 'and',
        'lekin': 'but',
        'lekun': 'but',
        'toh': 'then',
        'phir': 'then',
        'fir': 'then',

        # Prepositions (unambiguous only — 'main', 'se', 'ko' omitted)
        'mein': 'in',
        'ke': 'of',
        'ki': 'of',
        'ka': 'of',

        # Requirements
        'chahiye': 'needed',
        'chaiye': 'needed',
        'chiye': 'needed',
        'lagta': 'required',
        'lagte': 'required',
        'lagti': 'required',

        # Spelling corrections (domain-specific)
        'digree': 'degree',
        'cours': 'course',
        'qualifiction': 'qualification',
        'marit': 'merit',
        'proces': 'process',
    }

    # A letter repeated 3+ times is elongation ("kyaaa", "pleeease"); cut
    # it to two, then let SPELLING_VARIANTS settle the canonical form. Doubled
    # letters are left alone: they are ordinary spelling in both languages
    # ("fee", "school", "zaroori") - collapsing them turned "fee" into "fe".
    # Letters only: digit runs are real values ("Rs 1000", "2000s").
    _ELONGATION = re.compile(r'([a-z])\1{2,}')

    def __init__(self, use_translation: bool = False):
        """
        Args:
            use_translation: If True, also translate known Roman Urdu words to
                English. If False (the app's setting), only normalize spelling.
        """
        self.use_translation = use_translation

    def normalize(self, text: str) -> str:
        """Lowercase, undo elongation, and canonicalize spelling word by word.

        Punctuation and spacing are kept as they are.
        """
        if not text:
            return text
        return re.sub(r'\w+', lambda m: self._normalize_word(m.group(0)), text.lower())

    def _normalize_word(self, word: str) -> str:
        word = self._ELONGATION.sub(r'\1\1', word)
        word = self.SPELLING_VARIANTS.get(word, word)
        if self.use_translation:
            word = self.WORD_MAPPINGS.get(word, word)
        return word
