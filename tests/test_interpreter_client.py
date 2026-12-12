"""Interpreter translation client — unit tests with mocked HTTP (no DB,
no real network)."""
import pytest

from backend.app.services import interpreter_client as ic


class _Resp:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ic.requests.HTTPError(f"status {self.status_code}")


def test_translate_maps_batch_in_order(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured["json"] = json
        return _Resp(200, {
            "translatedText": ["The cat is cute", "Blonde gal!"],
            "detectedLanguage": {"language": "ja", "confidence": 0.98},
            "interpreter": {"engine": "llm", "engine_version": "ollama:x:12b"},
        })

    monkeypatch.setattr(ic.session, "post", fake_post)
    out = ic.translate(["ねこが可愛い", "青い空！"], base_url="http://i.lan")
    assert out["translations"] == ["The cat is cute", "Blonde gal!"]
    assert out["detected_lang"] == "ja"
    assert out["detected_confidence"] == 0.98   # surfaced for the detection guard
    assert out["engine_version"] == "ollama:x:12b"
    assert captured["json"]["q"] == ["ねこが可愛い", "青い空！"]
    assert captured["json"]["target"] == "en"
    # Source MUST stay "auto": an explicit source makes Interpreter skip detection
    # and report confidence 1.0, which would defeat the acceptance gate.
    assert captured["json"]["source"] == "auto"


def test_translate_passthrough_unchanged(monkeypatch):
    # Already-English items come back unchanged in their slot (engine "none").
    monkeypatch.setattr(ic.session, "post", lambda *a, **k: _Resp(200, {
        "translatedText": ["already english"],
        "detectedLanguage": {"language": "en"},
        "interpreter": {"engine": "none", "engine_version": None},
    }))
    out = ic.translate(["already english"], base_url="http://i.lan")
    assert out["translations"] == ["already english"]
    assert out["detected_lang"] == "en"
    assert out["engine"] == "none"


def test_translate_503_raises_unavailable(monkeypatch):
    monkeypatch.setattr(ic.session, "post", lambda *a, **k: _Resp(503, {}))
    with pytest.raises(ic.InterpreterUnavailable):
        ic.translate(["x"], base_url="http://i.lan")


def test_translate_connection_error_raises_unavailable(monkeypatch):
    def boom(*a, **k):
        raise ic.requests.ConnectionError("refused")

    monkeypatch.setattr(ic.session, "post", boom)
    with pytest.raises(ic.InterpreterUnavailable):
        ic.translate(["x"], base_url="http://i.lan")


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_translate_429_and_5xx_raise_unavailable(monkeypatch, code):
    # A gracefully-draining service behind a reverse proxy returns 429/502/503/504
    # — all mean "retry later", not an opaque error.
    monkeypatch.setattr(ic.session, "post", lambda *a, **k: _Resp(code, {}))
    with pytest.raises(ic.InterpreterUnavailable) as ei:
        ic.translate(["x"], base_url="http://i.lan")
    assert ei.value.retry_after is None


def test_translate_honours_retry_after_seconds(monkeypatch):
    monkeypatch.setattr(
        ic.session, "post",
        lambda *a, **k: _Resp(503, {}, headers={"Retry-After": "42"}),
    )
    with pytest.raises(ic.InterpreterUnavailable) as ei:
        ic.translate(["x"], base_url="http://i.lan")
    assert ei.value.retry_after == 42


def test_translate_retry_after_past_http_date_clamps_to_zero(monkeypatch):
    # HTTP-date form; a past date → non-negative clamp to 0 (deterministic).
    monkeypatch.setattr(
        ic.session, "post",
        lambda *a, **k: _Resp(
            503, {}, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}),
    )
    with pytest.raises(ic.InterpreterUnavailable) as ei:
        ic.translate(["x"], base_url="http://i.lan")
    assert ei.value.retry_after == 0.0


def test_translate_400_raises_bad_request(monkeypatch):
    monkeypatch.setattr(
        ic.session, "post", lambda *a, **k: _Resp(400, {"error": "bad target"})
    )
    with pytest.raises(ic.InterpreterBadRequest):
        ic.translate(["x"], base_url="http://i.lan")


def test_translate_empty_is_noop(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("should not call the service for an empty batch")

    monkeypatch.setattr(ic.session, "post", boom)
    assert ic.translate([], base_url="http://i.lan")["translations"] == []


def test_health_true_when_llm_up(monkeypatch):
    monkeypatch.setattr(
        ic.session, "get", lambda *a, **k: _Resp(200, {"engines": {"llm": True}})
    )
    assert ic.health("http://i.lan") is True


def test_health_false_when_engine_down(monkeypatch):
    monkeypatch.setattr(
        ic.session, "get", lambda *a, **k: _Resp(200, {"engines": {"llm": False}})
    )
    assert ic.health("http://i.lan") is False


def test_health_false_on_error(monkeypatch):
    def boom(*a, **k):
        raise ic.requests.ConnectionError("refused")

    monkeypatch.setattr(ic.session, "get", boom)
    assert ic.health("http://i.lan") is False


def test_health_false_when_url_empty():
    assert ic.health("") is False


# --- A plain LibreTranslate server ---------------------------------------------


def test_a_server_without_v1_paths_is_asked_at_translate(monkeypatch):
    asked = []

    def fake_post(url, json, timeout):
        asked.append((url, json["q"]))
        if url.endswith("/v1/translate"):
            return _Resp(404, {})
        # LibreTranslate: a percentage confidence, no interpreter block.
        return _Resp(200, {
            "translatedText": "The cat is cute",
            "detectedLanguage": {"language": "ja", "confidence": 90.0},
        })

    monkeypatch.setattr(ic.session, "post", fake_post)
    out = ic.translate(["ねこが可愛い"], base_url="http://translate.example.lan/")
    # One text goes as a string, the form every LibreTranslate version takes.
    assert asked == [
        ("http://translate.example.lan/v1/translate", "ねこが可愛い"),
        ("http://translate.example.lan/translate", "ねこが可愛い"),
    ]
    assert out["translations"] == ["The cat is cute"]
    assert out["detected_lang"] == "ja"
    assert out["detected_confidence"] == 0.9
    assert out["engine"] is None


def test_one_detection_per_text_reads_the_first(monkeypatch):
    monkeypatch.setattr(ic.session, "post", lambda *a, **k: _Resp(200, {
        "translatedText": ["Hello", "World"],
        "detectedLanguage": [{"language": "de", "confidence": 95}, {"language": "fr", "confidence": 60}],
    }))
    out = ic.translate(["Hallo", "Monde"], base_url="http://translate.example.lan")
    assert (out["detected_lang"], out["detected_confidence"]) == ("de", 0.95)


def test_health_of_a_libretranslate_server(monkeypatch):
    answers = {
        "http://translate.example.lan/v1/health": _Resp(404, {}),
        "http://translate.example.lan/health": _Resp(200, {"status": "ok"}),
    }
    monkeypatch.setattr(ic.session, "get", lambda url, **k: answers[url])
    assert ic.health("http://translate.example.lan") is True

    answers["http://translate.example.lan/health"] = _Resp(200, {"status": "loading"})
    assert ic.health("http://translate.example.lan") is False
    answers["http://translate.example.lan/health"] = _Resp(404, {})
    assert ic.health("http://translate.example.lan") is False


def test_a_v1_health_without_engines_counts_as_up(monkeypatch):
    monkeypatch.setattr(ic.session, "get", lambda *a, **k: _Resp(200, {"status": "ok"}))
    assert ic.health("http://translate.example.lan") is True


def test_detect_names_each_text_in_one_call(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured["url"], captured["json"] = url, json
        return _Resp(200, {"detections": [
            {"language": "ja", "confidence": 0.96, "chars": 6},
            {"language": "so", "confidence": 1.0, "chars": 3},
            {"language": "und", "confidence": 0.0, "chars": 0},
        ], "interpreter": {"duration_ms": 3, "version": "1.0.0"}})

    monkeypatch.setattr(ic.session, "post", fake_post)
    out = ic.detect(["その身体", "GYA HUH", "!!"], base_url="http://i.lan")
    assert captured["url"].endswith("/v1/detect")
    assert captured["json"] == {"q": ["その身体", "GYA HUH", "!!"]}
    assert out == [
        {"language": "ja", "confidence": 0.96, "chars": 6},
        {"language": "so", "confidence": 1.0, "chars": 3},
        {"language": "und", "confidence": 0.0, "chars": 0},
    ]


def test_detect_on_an_older_interpreter_says_so(monkeypatch):
    monkeypatch.setattr(ic.session, "post", lambda *a, **k: _Resp(404, {}))
    with pytest.raises(ic.DetectUnsupported):
        ic.detect(["text"], base_url="http://i.lan")


def test_detect_refuses_an_answer_that_does_not_match_the_texts(monkeypatch):
    monkeypatch.setattr(ic.session, "post", lambda *a, **k: _Resp(200, {"detections": []}))
    with pytest.raises(ic.InterpreterBadRequest):
        ic.detect(["a", "b"], base_url="http://i.lan")


def test_a_latin_language_named_from_a_few_letters_is_not_trusted():
    assert ic.trusted_language("so", 1.0, 0.9, chars=3) is None
    assert ic.trusted_language("de", 1.0, 0.9, chars=ic.MIN_LATIN_CHARS) == "de"
    # CJK is script-detected: a short line is still Japanese.
    assert ic.trusted_language("ja", 0.96, 0.9, chars=2) == "ja"
    # Asked through translate, the count is unknown: confidence alone decides.
    assert ic.trusted_language("de", 1.0, 0.9) == "de"


def test_detect_sends_the_language_context_and_reports_interpreters_version(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured["json"] = json
        return _Resp(200, {
            "detections": [{"language": "ja", "confidence": 0.9, "chars": 4}],
            "interpreter": {"duration_ms": 2, "version": "1.2.0"},
        })

    monkeypatch.setattr(ic.session, "post", fake_post)
    about = {}
    ic.detect(["その身体"], base_url="http://i.lan", candidates=["en", "ja"],
              hints={"ja": 0.7, "en": 0.3}, about=about)
    assert captured["json"] == {
        "q": ["その身体"], "candidates": ["en", "ja"], "hints": {"ja": 0.7, "en": 0.3},
    }
    assert about["version"] == "1.2.0"


def test_ocr_sends_the_file_with_the_language_context(monkeypatch):
    captured = {}

    def fake_post(url, data, files, timeout):
        captured.update(url=url, data=data, files=files, timeout=timeout)
        return _Resp(200, {"regions": [], "text_found": False})

    monkeypatch.setattr(ic.session, "post", fake_post)
    out = ic.ocr(b"bytes", filename="page.jpg", base_url="http://i.lan/",
                 candidates=["en", "ja"], hints={"ja": 0.7, "en": 0.3})
    assert out == {"regions": [], "text_found": False}
    assert captured["url"] == "http://i.lan/v1/ocr"
    assert captured["data"] == {"mode": "auto", "candidates": "en,ja", "hints": "ja:0.7,en:0.3"}
    assert captured["files"] == {"file": ("page.jpg", b"bytes")}


@pytest.mark.parametrize("status", [400, 413])
def test_ocr_refuses_the_picture_it_cannot_read(monkeypatch, status):
    monkeypatch.setattr(
        ic.session, "post",
        lambda *a, **k: _Resp(status, {"detail": "image too large"}),
    )
    with pytest.raises(ic.PictureRefused, match=f"HTTP {status}: image too large"):
        ic.ocr(b"x", filename="p.png", base_url="http://i.lan")


def test_ocr_a_read_that_runs_long_is_the_pictures_but_a_busy_service_is_not(monkeypatch):
    def slow(*a, **k):
        raise ic.requests.ReadTimeout("read timed out")

    monkeypatch.setattr(ic.session, "post", slow)
    with pytest.raises(ic.PictureRefused, match="no answer within 5 s"):
        ic.ocr(b"x", filename="p.png", base_url="http://i.lan", timeout=5)

    monkeypatch.setattr(
        ic.session, "post", lambda *a, **k: _Resp(503, {}, {"Retry-After": "30"}),
    )
    with pytest.raises(ic.InterpreterUnavailable) as busy:
        ic.ocr(b"x", filename="p.png", base_url="http://i.lan")
    assert busy.value.retry_after == 30

    def unreachable(*a, **k):
        raise ic.requests.ConnectTimeout("connect timed out")

    monkeypatch.setattr(ic.session, "post", unreachable)
    with pytest.raises(ic.InterpreterUnavailable):
        ic.ocr(b"x", filename="p.png", base_url="http://i.lan")
