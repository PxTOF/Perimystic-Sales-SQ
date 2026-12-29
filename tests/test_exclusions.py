"""The do-not-contact list: every line that is taken must also match. A line that cannot match is refused in plain words."""

from __future__ import annotations

import pytest

from brain import exclusions, onboard, paths

MIRA = "mira@shop1.example.com"
BRAND = {"name": "Clay Shop 1", "website": "https://shop1.example.com", "contact_email": MIRA}
GOOD = [
    MIRA, "Mira <mira@shop1.example.com>", '"Sample, Mira" <Mira@Shop1.example.com>', "<mira@shop1.example.com>", "mailto:mira@shop1.example.com",
    "mailto:mira@shop1.example.com?subject=Hi", "Mira <mailto:mira@shop1.example.com>", "mira@shop1.example.com.", "mira+news@shop1.example.com",
]  # fmt: skip
WRONG = [
    "mira@shop1.example.com, kim@shop1.example.com", "mira@shop1.example.com kim@shop1.example.com", "mira@shop1.example.com;kim@shop1.example.com",
    "Kim <kim@shop1.example.com>, Mira <mira@shop1.example.com>", "kim@shop1.example.com <mira@shop1.example.com>", "@shop1.example.com",
    "*@shop1.example.com", "mira@shop1", "mira@", "mira", "a@b@shop1.example.com",
]  # fmt: skip


def put(**cells):
    exclusions.csv.writer(file := paths.exclusions().open("a", encoding="utf-8", newline="")).writerow([cells.get(k, "") for k in exclusions.HEADER])
    file.close()


@pytest.mark.parametrize("email", GOOD)
def test_an_email_that_is_taken_also_matches(home, email):
    exclusions.add(email=email)
    assert exclusions.hit({}, MIRA) and exclusions.named_in(f"Write to {exclusions.read()[0]['email']} now")
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\n")
    put(email=email)
    assert exclusions.hit({}, MIRA)


@pytest.mark.parametrize("email", WRONG)
def test_an_email_that_could_never_match_is_refused(home, email):
    before = paths.exclusions().read_text()
    with pytest.raises(ValueError, match="email"):
        exclusions.add(email=email)
    assert paths.exclusions().read_text() == before
    put(email=email)
    with pytest.raises(exclusions.ListBroken, match="Line 2"):
        exclusions.hit(BRAND, MIRA)


@pytest.mark.parametrize("site", ["https://www.instagram.com/clayshop", "gmail.com", "m.facebook.com/clayshop", "in.linkedin.com/company/clayshop"])
def test_a_website_of_many_people_is_refused(home, site):
    with pytest.raises(ValueError, match="own website"):
        exclusions.add(domain=site)
    put(domain=site)
    with pytest.raises(exclusions.ListBroken, match="Line 2.*many people"):
        exclusions.read()


def test_a_shop_page_of_its_own_is_fine(home):
    exclusions.add(domain="clayshop.etsy.com")
    assert exclusions.hit({"website": "https://clayshop.etsy.com"}) and not exclusions.hit({"website": "https://other.etsy.com"})


MEENA, MONA = "\u092e\u0940\u0928\u093e", "\u092e\u094b\u0928\u093e"


def test_vowel_signs_of_hindi_are_letters(home):
    assert exclusions.spoken(MEENA) == MEENA and exclusions.spoken(MONA) == MONA
    exclusions.add(brand=MEENA)
    assert exclusions.hit({"name": f" {MEENA}! "}) and not exclusions.hit({"name": MONA})
    assert exclusions.named_in(f"\u0928\u092e\u0938\u094d\u0924\u0947 {MEENA}, ...") == [MEENA] and not exclusions.named_in(MONA)


@pytest.mark.parametrize(("one", "two"), [
    ("Caf\u00e9 Faux", "cafe-FAUX"), ("Cafe\u0301 & Co", "Caf\u00e9 and Co"), ("\u039a\u0391\u03a6\u0395", "\u03ba\u03b1\u03c6\u03ad"), ("Mira\u2019s", "Miras"),
    ("\u091c\u093c\u0930\u093e", "\u091c\u0930\u093e"), ("\u0915\u094d\u200d\u0937", "\u0915\u094d\u0937"), ("Fern \u2764\ufe0f Lane", "Fern Lane"),
])  # fmt: skip
def test_two_spellings_of_one_name_stay_the_same(one, two):
    assert exclusions.spoken(one) == exclusions.spoken(two) != ""


@pytest.mark.parametrize("email", [
    "\u200bmira@shop1.example.com", "mira\u200b@shop1.example.com", "\ufeffmira@shop1.example.com", "mira\uff20shop1.example.com",
    "Mira Sample (mira@shop1.example.com)", "mira@shop1.example.com (Mira)", "mira@shop1.example.com,", "'mira@shop1.example.com'",
    "Email: mira@shop1.example.com", "mailto://mira@shop1.example.com",
])  # fmt: skip
def test_an_email_from_a_web_page_or_a_mail_program_matches(home, email):
    exclusions.add(email=email)
    assert exclusions.read()[0]["email"] == MIRA and exclusions.hit({}, MIRA)
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\n")
    put(email=email)
    assert exclusions.hit({}, MIRA)


@pytest.mark.parametrize("email", ["Mira mira@shop1.example.com", "Mira (kim@shop1.example.com) mira@shop1.example.com", "a@b.example.com (mira@shop1.example.com)", "@" * 300])
def test_a_doubtful_email_is_still_refused(home, email):
    with pytest.raises(ValueError, match="one email"):
        exclusions.add(email=email)


@pytest.mark.parametrize("name", ["https://www.instagram.com/p/AbC", "instagram.com/reel/abc"])
def test_the_link_of_one_post_is_no_instagram_name(home, name):
    with pytest.raises(ValueError, match="Instagram"):
        exclusions.add(instagram=name)
    assert exclusions.handle("instagram.com/stories/mira.pots/12") == exclusions.handle("\u200b" "@Mira.Pots") == "mira.pots"


@pytest.mark.parametrize(("listed", "words"), [
    ({"brand": "Fern Lane"}, "We saw Fern Lane's pots."), ({"brand": "Fern Lane"}, "We saw FernLane."), ({"brand": "FernLane"}, "We saw Fern Lane."),
    ({"brand": "Fern Lane"}, "Fern L\u200bane"), ({"person": "Mira Sample"}, "Mira Sample\u2019s work"), ({"brand": "\u82b1\u5e97"}, "\u6211\u4eec\u5728\u82b1\u5e97\u5de5\u4f5c"),
    ({"domain": "fern.example.com"}, "See www.fern.example.com"), ({"domain": "fern.example.com"}, "See shop.fern.example.com"),
    ({"domain": "fern.example.com"}, "fern\u200b.example.com"), ({"domain": "f\u00e9rn.example.com"}, "See f\u00e9rn.example.com"),
])  # fmt: skip
def test_a_listed_name_is_found_in_other_shapes(home, listed, words):
    exclusions.add(**listed)
    assert exclusions.named_in(words)


def test_words_that_only_look_like_a_listed_name_pass(home):
    exclusions.add(brand="Lamp")
    exclusions.add(brand="Into")
    exclusions.add(domain="fern.example.com")
    exclusions.add(instagram="sample.pots")
    assert exclusions.named_in("Your lamps are lit in to the night. See my-fern.example.com and mira.sample.pots") == []


@pytest.mark.parametrize(("listed", "brand"), [
    ({"brand": "$$$"}, {"name": "$$$"}), ({"brand": "And"}, {"name": "and"}), ({"brand": "\u00d8re"}, {"name": "Ore"}),
    ({"person": "Sample, Mira"}, {"contact_name": "Mira Sample"}), ({"brand": "Fern\u00adLane"}, {"name": "Fernlane"}),
])  # fmt: skip
def test_a_listed_name_in_another_spelling_is_stopped(home, listed, brand):
    exclusions.add(**listed)
    assert exclusions.hit(brand) and not exclusions.hit({"name": "+++", "contact_name": "Kim Sample"}) and not exclusions.hit({"name": ""})


def test_a_line_that_would_break_the_file_is_refused(home):
    exclusions.add(brand="Fern Lane")
    before = paths.exclusions().read_bytes()
    for cell in ({"brand": "A" * 131_073}, {"person": "A" * 301}, {"brand": "Fern", "reason": "x" * 2500}):
        with pytest.raises(ValueError, match="too long"):
            exclusions.add(**cell)
    with pytest.raises(ValueError, match="too long"):  # no line before it is saved either
        onboard.save_never(None, f"Blue Kites\n{'B' * 301}", "")
    assert paths.exclusions().read_bytes() == before
    exclusions.add(brand="B" * 300, reason="r" * 300)
    assert len(exclusions.read()) == 2


@pytest.mark.parametrize("listed, written", [
    ("Paper Moon Candles", "P\u0430per Moon Candles"), ("Paper Moon Candles", "Paper M\u03bfon C\u0430ndl\u0435s"), ("Coco", "\u0441\u043e\u0441\u043e"),
    ("Coco", "\u0421\u041e\u0421\u041e"), ("\u041d\u043e\u0441\u0438\u043a", "\u041d\u041e\u0421\u0418\u041a"),
])  # fmt: skip
def test_letters_that_only_look_right_hide_nobody(home, listed, written):
    exclusions.add(brand=listed)
    assert exclusions.hit({"name": written}) == listed and exclusions.named_in(f"We like {written} a lot.") == [listed]


def test_other_names_in_other_alphabets_stay_free(home):
    exclusions.add(brand="Coco")
    assert not exclusions.hit({"name": "\u041a\u043e\u0444\u0435"}) and not exclusions.hit({"name": "Cocoa \u0394"})


@pytest.mark.parametrize("how", ["missing", "folder", "no rights", "only to read"])
def test_a_list_that_cannot_be_changed_says_so_in_plain_words(home, how):
    file = paths.exclusions()
    file.chmod({"no rights": 0, "only to read": 0o400}.get(how, 0o600))
    if how in ("missing", "folder"):
        file.unlink()
    if how == "folder":
        file.mkdir()
    for change in (lambda: exclusions.add(brand="Fern Lane"), lambda: onboard.drop_never({"brand": "Fern Lane"})):
        with pytest.raises(exclusions.ListBroken, match="exclusions.csv"):
            change()


def test_a_last_line_that_is_whole_needs_no_return(home):
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\nFern Lane,,,,,")
    assert exclusions.read()[0]["brand"] == "Fern Lane"
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\nFern Lane\n")  # typed by hand
    assert exclusions.read()[0]["brand"] == "Fern Lane"
    paths.exclusions().write_text(",".join(exclusions.HEADER) + "\nFern La")
    with pytest.raises(exclusions.ListBroken, match="last line"):
        exclusions.read()
