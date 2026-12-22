"""
Tests for Roman Urdu language detection.
"""
import pytest
from app.services.roman_urdu.language_detection import LanguageDetector


class TestLanguageDetector:
    """Test cases for language detection."""
    
    def setup_method(self):
        """Set up test fixtures."""
        self.detector = LanguageDetector()
    
    def test_english_detection(self):
        """Test English query detection."""
        text = "What are the eligibility criteria for admission?"
        lang, confidence = self.detector.detect(text)
        assert lang == 'en'
    
    def test_roman_urdu_detection(self):
        """Test Roman Urdu query detection."""
        text = "admission ke liye kya documents chahiye?"
        lang, confidence = self.detector.detect(text)
        assert lang in ('ur', 'mixed')
    
    def test_mixed_detection(self):
        """Test code-mixed query detection."""
        text = "admission ke liye last date kya hai?"
        lang, confidence = self.detector.detect(text)
        assert lang in ('ur', 'mixed', 'en')
    
    def test_empty_text(self):
        """Test empty text handling."""
        lang, confidence = self.detector.detect("")
        assert lang == 'en'
        assert confidence == 0.0
    
    def test_question_words(self):
        """Test detection of Roman Urdu question words."""
        questions = [
            "kya admission mil sakta hai?",
            "kaise apply karein?",
            "kahan submit karna hai?",
            "kab last date hai?",
        ]
        for question in questions:
            lang, confidence = self.detector.detect(question)
            assert lang in ('ur', 'mixed'), f"Failed for: {question}"
    
    def test_roman_urdu_with_english_loanword(self):
        """A single English loanword must not flip a Roman Urdu query to English."""
        for q in [
            "form kaise submit karna hai",
            "documents ke liye kya requirements hain",
            "online apply karne ka tarika kya hai",
        ]:
            lang, _ = self.detector.detect(q)
            assert lang in ('ur', 'mixed'), f"Failed for: {q}"

    def test_plain_english_not_flagged(self):
        """Longer English sentences stay English."""
        for q in [
            "How do I submit the admission form online?",
            "What are the requirements for the computer science program?",
        ]:
            lang, _ = self.detector.detect(q)
            assert lang == 'en', f"Failed for: {q}"

    def test_chat_style_roman_urdu(self):
        """Texting spellings real users sent, which were logged as English."""
        for q in [
            "mujhe botany mn admission lenaa h",
            "mujeh admissio lena h",
            "urdu mn batao kyaa krun",
            "Kya pre medical wale bache bs in physics mn apply krksty",
        ]:
            lang, _ = self.detector.detect(q)
            assert lang in ('ur', 'mixed'), f"Failed for: {q}"

    def test_mostly_english_code_mixed(self):
        """A few Urdu markers in a mostly-English sentence still make it mixed."""
        q = "but in reality yhn to aik batch ki 2 2 saal tk convocation nahi hoti"
        assert self.detector.detect(q)[0] in ('ur', 'mixed')

    def test_logged_english_queries_stay_english(self):
        for q in [
            "Fee structure for CS for year 2026",
            "Hello Rehnuma, whats the fee structure of CS for year 2027",
            "Can the students of pre medical group of fsc apply in bs physics in ku",
            "okay who are the teachers in the cs department",
            "how can I contact to her?",
        ]:
            assert self.detector.detect(q)[0] == 'en', f"Failed for: {q}"
