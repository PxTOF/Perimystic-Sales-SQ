"""Replies as real people write them, and the flag that each one gets. All of them are invented."""

from __future__ import annotations

import pytest

from brain import replies

FRIENDLY = [  # (the text, the flags that it may have). None of them may shut the drafts
    ("Do you also make stop-motion films?", ""),
    ("Your email landed in my spam folder, sorry! I love the idea.", ""),
    ("Please don't call, just send me the details here.", ""),
    ("Hi Robin, I'm good, thank you. Tell me more about the films.", "no"),
    ("Sorry, but I only saw your email now. Yes, please send me an example!", ""),
    ("Unfortunately I missed your first email. This sounds lovely, tell me more.", ""),
    ("No, we have never worked with a film studio before. Can you show me some examples?", "no"),
    ("We don't need a script, only the film.", "later"),
    ("I'm not the right person for this. Please write to hello@shop.example.com", "person"),
    ("I got your email and would love to talk soon.", ""),
    ("I was on holiday, sorry for the late answer. Yes, tell me more!", ""),
    ("Our customers complain that our photos are too dark. Can you help?", ""),
    ("how did you find our little shop? We like your idea.", ""),
    ("Hi, I'm Sue from the shop. Tell me more!", ""),
    ("Drop me a line next week and we will see.", "date"),
    ("Sounds good, drop us a message with some examples.", ""),
    ("We don't want to lose our style. How do you work?", ""),
    ("Not interested in a call, but please send me some examples.", "no"),
    ("At first I thought this was a scam. Now I love it, tell me more!", "angry"),
    ("I hate the waste of plastic, and so do our customers. Can you show this in a film?", ""),
    ("I don't want to be a bother, but can you show me one of your films?", ""),
    ("No need to apologise. Yes, we are interested.", ""),
    ("I'm on holiday until Sunday, but yes please, send me more.", "auto date"),
    ("I'm back in the office now. Let's talk!", ""),
    ("We are a one-stop shop for candles. What could a film show?", ""),
    ("I'll pass this on to my sister, she does our videos. She will love it.", ""),
    ("Your film made people stop at our window. We want one too!", ""),
    ("Our website is ridiculous, I know. Would love to see your ideas.", "angry"),
    ("Why not? Show me what you have.", ""),
    ("Yes!", ""),
    ("ok sure", ""),
    ("Perfect, go ahead.", ""),
    ("We went with someone else last year and it was bad. Tell me more about you.", "no"),
    ("Please remove the logo from the example and send me the details again.", ""),
    ("We don't need more photos, we need films!", "later"),
    ("We picked another lamp for the film, the blue one. I like your plan!", ""),
    ("Your example is good enough! When can we start?", "date"),
    ("Don't forget our address is on the website. Come by any time!", ""),
]
NOT_NOW = [  # (the text, the flag that shuts the drafts)
    ("Thanks, but we are going in another direction.", "no"),
    ("We have decided to go with someone else.", "no"),
    ("Pass.", "no"),
    ("Thanks, we'll give it a miss.", "no"),
    ("We will skip this one.", "no"),
    ("We politely decline.", "no"),
    ("Hard no.", "no"),
    ("Hey, thanks but no thanks.", "no"),
    ("We won't be moving forward with this.", "no"),
    ("Sounds great, but we are not interested.", "no"),
    ("I love your work, but we'll pass on this.", "no"),
    ("We would love to see it, but it's a no from us.", "no"),
    ("Not interested. How did you find us?", "no"),
    ("Nee, bedankt.", "no"),
    ("Nej tack.", "no"),
    ("Nicht interessiert.", "no"),
    ("Kein Bedarf.", "no"),
    ("Não, obrigado.", "no"),
    ("Hayır teşekkürler", "no"),
    ("Unfortunately we have no budget for this.", "no"),
    ("Sorry, but this is nothing for our shop.", "no"),
    ("We don't need any videos.", "no"),
    ("No. Please don't tell me more.", "no"),
    ("Enough emails from you.", "stop"),
    ("This is going straight to spam.", "stop"),
    ("I would appreciate it if this was the last email.", "stop"),
    ("Please, no emails.", "stop"),
    ("Quit emailing me.", "stop"),
    ("Yes, I read it. Please never write to us again.", "stop"),
    ("Don't call us, and don't write to us.", "stop"),
    ("Your mail is spam.", "stop"),
    ("Stop.", "stop"),
    ("Where did you get my address?", "delete"),
    ("Please delete the data that you have about us.", "delete"),
    ("Send me your address. My lawyer will write to you.", "angry"),
    ("I will complain about you.", "angry"),
    ("Why do you waste my time?", "angry"),
    ("I am out of office until 5 May. For orders please write to our shop.", "auto"),
    ("Thank you for your message. We have received your email and will answer soon.", "auto"),
    ("I am on parental leave. Do you need help? Please ask my colleague.", "auto"),
]
IN_DOUBT = [  # (the text, a flag that must stand there). The words are not clear, so the app only warns
    ("We are good over here, thanks.", "no"),
    ("We already have an agency for our films.", "later"),
    ("Maybe next year.", "later"),
    ("Thank you for your message.", "later"),
    ("We closed the shop in spring.", "later"),
    ("All the best for your work.", "later"),
    ("Ei kiitos.", "language"),
    ("We zijn niet geïnteresseerd", "language"),
    ("Too expensive for a small shop.", "later"),
    ("Sorry, wrong person.", "person"),
]


def flags(text):
    return {f["name"]: f["shut"] for f in replies.read(text)}


@pytest.mark.parametrize(("text", "may"), FRIENDLY)
def test_a_friendly_reply_is_never_shut(text, may):
    found = flags(text)
    assert not any(found.values()) and set(found) <= set(may.split()), found


@pytest.mark.parametrize(("text", "name"), NOT_NOW)
def test_a_clear_no_or_stop_is_always_shut(text, name):
    assert flags(text).get(name), flags(text)


@pytest.mark.parametrize(("text", "name"), IN_DOUBT)
def test_in_doubt_there_is_a_warning(text, name):
    assert name in flags(text), flags(text)


# These were written after the rules, to see how the rules do with words that nobody had in mind.


@pytest.mark.parametrize("text", [
    "Hey Robin! This looks amazing, we would be up for it.", "Oh wow, you really looked at our lamps. Thank you! What would you need from us?", "Not now, but please write again in autumn.",
    "Can't talk now, on the road. Send me a text with the main points.", "We never did video before. Is it hard?", "No budget right now, but I'd love to stay in touch.",
    "Our agency stopped working with us last month, so good timing!", "Haha I nearly deleted your email. Good thing I didn't. Tell me more.", "Is this spam or are you a real person? If real, I like the idea.",
    "I will be away until Monday but I want to do this.", "You can remove the last sentence about our prices, the rest is fine. Let's do it.", "We have a guy for photos, but nobody for films. So yes!",
    "Unfortunately our shop is closed on Mondays, but you can come on any other day.", "Forget the lamps, our new cups are much better for a film!", "I can't open the link, can you send it again?",
    "I'm out of my depth with video, so help is welcome.", "We only have a phone and no camera, can you still help us?", "Not yet, first we finish the new cups. Then yes!", "Can you stop by the studio next week?",
    "Our old films were rubbish and nobody watched them. Show us better ones!", "Please don't use music in the film. Apart from that I like it.", "No idea what a film like this involves, please explain.",
])  # fmt: skip
def test_more_friendly_replies_stay_open(text):
    assert not any(flags(text).values()), flags(text)


@pytest.mark.parametrize("text", [
    "We're happy with our current partner.", "Thanks but we do all of this ourselves.", "Not at this stage, sorry.", "Our plate is full.", "We'll leave it for now.", "Leave us be.", "Get off my back.",
    "I never signed up for this.", "You are blocked.", "Mira is no longer with the company.", "Delivery has failed to these recipients.", "Vielen Dank, aber wir haben schon eine Agentur.",
    "No estamos interesados, gracias.", "Sorry, can't help you.", "Not our cup of tea.", "We don't see a fit here.", "That's a no then.", "It's a pass from me.", "Going to pass, but good luck!",
    "There is no budget for this.", "Why are you emailing me? I never gave you my address.", "How did you get this address?", "What is this rubbish?", "Your message could not be delivered.",
    "Ingen interesse, tak.", "Ho gia un'agenzia.", "Life is too short for cold emails.",
])  # fmt: skip
def test_more_refusals_get_at_least_a_warning(text):
    assert {"stop", "delete", "no", "angry", "auto", "later", "language"} & set(flags(text)), flags(text)


@pytest.mark.xfail(strict=True, reason="Fixed rules do not understand these. The guide says that you always read the reply yourself.")
@pytest.mark.parametrize(("text", "shut"), [
    ("Stop it, this is so cute! We are in.", False), ("I must say no to a call, I hate calls. Email is fine. What do you need?", False),  # a hard word in a friendly text
    ("Our lawyer friend also has a shop, she would like a film too.", False), ("Great, one more sales email. Just what I needed.", True),  # a joke
    ("Do I look like somebody who needs a film?", True), ("Sure, when hell freezes over.", True),
])  # fmt: skip
def test_what_the_rules_still_get_wrong(text, shut):
    assert any(flags(text).values()) == shut
