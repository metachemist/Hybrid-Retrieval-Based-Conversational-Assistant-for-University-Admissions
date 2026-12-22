"""
Tests for Roman Urdu normalization.
"""
import pytest

from app.services.roman_urdu.normalization import RomanUrduNormalizer


class TestRomanUrduNormalizer:
    """Test cases for Roman Urdu normalization."""

    def setup_method(self):
        self.normalizer = RomanUrduNormalizer(use_translation=False)

    @pytest.mark.parametrize("word", ["fee", "school", "committee", "degree", "zaroori", "need", "free"])
    def test_doubled_letters_are_kept(self, word):
        """Doubled letters are ordinary spelling; collapsing them turned "fee" into "fe"."""
        assert self.normalizer.normalize(word) == word

    @pytest.mark.parametrize("text,expected", [
        ("kyaaa", "kya"),
        ("zaroooori", "zaroori"),
        ("pleeeease", "pleease"),
    ])
    def test_elongation_is_undone(self, text, expected):
        assert self.normalizer.normalize(text) == expected

    def test_digit_runs_are_kept(self):
        assert self.normalizer.normalize("fee 1000 rs") == "fee 1000 rs"

    @pytest.mark.parametrize("text,expected", [
        ("admisn", "admission"),
        ("documnets", "documents"),
        ("fe", "fee"),
        ("marit", "merit"),
        ("chaiye", "chahiye"),
        ("kese", "kaise"),
    ])
    def test_spelling_variants(self, text, expected):
        assert self.normalizer.normalize(text) == expected

    def test_no_translation_by_default(self):
        """The app normalizes spelling only; Roman Urdu stays Roman Urdu."""
        assert self.normalizer.normalize("kya fee chahiye") == "kya fee chahiye"

    def test_translation_when_enabled(self):
        translator = RomanUrduNormalizer(use_translation=True)
        assert translator.normalize("kyaa fee chahiye") == "what fee needed"

    def test_mixed_query_english_untouched(self):
        assert (
            self.normalizer.normalize("Fee structure kya hai for BS programs?")
            == "fee structure kya hai for bs programs?"
        )

    def test_empty_text(self):
        assert self.normalizer.normalize("") == ""
        assert self.normalizer.normalize(None) is None

    def test_punctuation_preservation(self):
        text = "admission ke liye kya documents chahiye?"
        assert self.normalizer.normalize(text) == text
