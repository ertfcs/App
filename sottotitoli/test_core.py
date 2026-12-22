from core import Cue, fix_accents, layout, parse_srt, pick_subtitle, sentences, to_srt, to_vtt, translate

CUES = [Cue(0, 1.5, "Hello"), Cue(1.5, 3661.007, "World")]
IT = {"Hello.": "Ciao.", "World.": "Mondo."}


def test_srt_roundtrip():
    assert parse_srt(to_srt(CUES)) == CUES
    assert "01:01:01,007" in to_srt(CUES)


def test_vtt_escapes_markup():
    assert "a &lt;b&gt; &amp;" in to_vtt([Cue(0, 1, "a <b> &")])


def test_sentences_are_rebuilt_across_cues():
    out = sentences([Cue(0, 2, "We took the designs"), Cue(2, 4, "and shared them. Then"), Cue(4, 5, "we left.")])
    assert [c.text for c in out] == ["We took the designs and shared them.", "Then we left."]
    assert out[0].start == 0 and 2 < out[0].end == out[1].start < 4 and out[1].end == 5


def test_sentences_not_joined_across_a_pause():
    assert len(sentences([Cue(0, 1, "one"), Cue(10, 11, "two")])) == 2


def test_translate_keeps_timing():
    out = translate([Cue(0, 1.5, "Hello."), Cue(1.5, 3, "World.")], "en", lambda p: None,
                    lambda ts, lang: [IT[t] for t in ts])
    assert out == [Cue(0, 1.5, "Ciao."), Cue(1.5, 3, "Mondo.")]


def test_layout_splits_long_text_without_losing_words():
    text = "parola " * 40
    out = layout([Cue(10, 20, text)])
    assert all(len(l) <= 42 for c in out for l in c.text.split("\n"))
    assert all(c.text.count("\n") <= 1 for c in out)
    assert " ".join(c.text for c in out).split() == text.split()
    assert out[0].start == 10 and abs(out[-1].end - 20) < 1e-6


def test_pick_subtitle():
    assert pick_subtitle({"subtitles": {"en": [], "it-IT": []}}) == "it-IT"
    assert pick_subtitle({"subtitles": {"en": [], "fr": []}, "language": "fr"}) == "fr"
    assert pick_subtitle({"subtitles": {"live_chat": []}}) is None


def test_fix_accents():
    assert fix_accents("Finche' puo', si'. E' un po' di verita'") == "Finché può, sì. È un po' di verità"


def test_layout_leaves_no_orphan_words():
    text = "Ma sarebbe come 10 miliardi di dollari di ricerca e sviluppo e poi ora è come open source."
    out = layout([Cue(0, 4, text)])
    assert len(out) == 2 and min(c.end - c.start for c in out) > 1.5


def test_layout_merges_flashes():
    assert [c.text for c in layout([Cue(0, 0.2, "Sì."), Cue(0.2, 2, "È vero.")])] == ["Sì. È vero."]
