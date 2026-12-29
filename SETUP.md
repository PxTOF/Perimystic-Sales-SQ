# Set up and daily use

The first time, the app takes you through 3 steps:

1. **Tell it about your brand.** 10 short questions in **Ask your Brain**, one at a time.
2. **Connect Gmail and AI.** Two pages. You can skip both and do them later.
3. **Start finding clients.** One big button.

You always see which step is done, which one is now and which one comes later. The app sets itself up from your answers.

- There is one question on each page. Each answer is saved when you press **Next**, or **Done** on the last page. A key is saved only when you press **Save key**.
- You can close the window and go on later. Closing it stops the app, so start the app again then.
- Some questions have **Skip for now**. Words in the box are not saved when you skip. If you empty a box about your company and skip, the old answer is gone.
- You can change each answer later.
- You can also answer all 22 questions of **Ask your Brain** at the start. Then the questions of steps 1 and 2 are not asked again.
- Or press **let Claude or Muse ask you**. Then you talk with an AI agent, and it writes down your answers. See [When an AI agent helps you](#when-an-ai-agent-helps-you).

## Steps 1 and 2: the questions

Numbers 1 to 10 are step 1. Numbers 11 and 12 are step 2. The company in these examples is invented. You see your own names there.

| | The question | What it is for | Can you skip it? |
|---|---|---|---|
| 1 | **What is your company called?** | The name of your company. You can add your website, like `https://shop.example.com`. Only your own links may stand in an email. | No |
| 2 | **Who writes for Paper Boat Films?** | Your name. It stands in the From line and at the end of each email. | No |
| 3 | **Robin, what does Paper Boat Films sell?** | One or two short sentences. | No |
| 4 | **Who do you want as a client?** | The best client you can have. | No |
| 5 | **And who should we skip?** | Kinds of companies that do not fit you, like big chains. | Yes |
| 6 | **What do you offer in a first email?** | One small, clear offer in one or two short sentences, and the question at the end of each email. No price. The word "free" counts as a price too, like in "a free audit" or "a free call". | No |
| 7 | **How should Paper Boat Films sound?** | Pick a voice or write your own. It works only with an AI. | No |
| 8 | **What can you prove?** | True things about your work, one on each line. The agents may say only these things about your work. An AI can still be wrong, so read each email. | Yes |
| 9 | **Are there rules for every email?** | Things to always do or never do. They work only with an AI. | Yes |
| 10 | **Is there anybody we must never write to?** | Names, websites, emails or Instagram names, one on each line. Leave it empty and go on when there is nobody. If you skip it, Home asks again before your first yes. | Yes |
| 11 | **Which Gmail account should send?** | Your Gmail address and an app password from Google. | Yes |
| 12 | **Who should do the thinking?** | Pick free AI keys, Claude or Muse. An AI then writes and checks the emails. The app also works without one. | Yes |

### Number 11: the Gmail app password

An app password is a special password with 16 letters. It is not your normal password. Never paste your normal password.

1. Turn on 2-Step Verification in your Google account.
2. Open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Make an app password and copy the 16 letters.
4. Paste them in the app. They go into the Keychain of your Mac.

You can skip this. Then no email can leave until you add an account in **Settings**.

### Number 12: who does the thinking

You see three cards. Pick one. You can change it later: open **Settings** and press **Connect your brain**.

- **Free AI keys** are the easiest way to start without paying. Read on below.
- **Claude** needs Claude Code and a paid Claude plan. See [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md).
- **Muse** needs the Muse app of Meta. See [CONNECT-MUSE.md](CONNECT-MUSE.md).

Without an AI:

- Scout reads only the main facts of a website.
- The Writer makes simple texts from your own words. It does not use your voice or your own rules.
- The Auditor checks only the fixed rules. Check your own rules yourself.

## The Terms and Conditions, and sharing

The first page of the app is **Before you start**. Press **Terms and Conditions** there and read them. Then tick the box and press **Continue**. The box is always empty at first, and without the tick the app does not go on.

Accepting the terms also switches on that the app shares usage and data with Perimystic. This holds your name and email address, and also the names, email addresses and phone numbers of other people. If you may not pass them on, switch it off right after.

Nothing is shared before you accept. You can switch it off or on at any time: press **Switch sharing off** on the page with the 3 steps, or later open **Settings**, then **Share usage**. The app works the same without it. At the bottom of **Settings** you find the terms that you accepted, with the day, to read or print them. [PRIVACY.md](PRIVACY.md#sharing-usage-with-perimystic) has the whole list, and it says what switching off deletes and what it cannot delete.

## Connect your brain

Open **Settings** and press **Connect your brain**. The page shows the three ways, if they work now, and their limits. Whatever you pick, no email leaves without your yes.

### Free AI keys

One key is enough to start, but a key from NVIDIA helps only with websites. Press **Get a key**, make a key on that website, paste it, press **Save key**, then press **Test**. Cloudflare also needs your Account ID. The page has a box for it.

| Service | Reading websites | Writing and checking | Better words in a live call |
|---|---|---|---|
| Gemini, Groq, OpenRouter, Cloudflare, Z.ai, OmniRoute, FreeLLMAPI | Yes | Yes | Yes |
| NVIDIA | Yes | No | No |

Free plans have limits, and they change. Do not add money to these accounts for this app.

**OmniRoute and FreeLLMAPI** are not services on the internet. They are apps of their own that you may already run on this Mac, and they hand a question on to other AI services. This app asks them last, and only after you pasted their key. It cannot see which service then reads the text. So keep only free services in them, and only those that you trust.

**When one is full, the next one takes over.** You do not have to do anything. The app first tries your next key of the same service, and then the next service. The one that is full rests for a while.

**You can save up to 3 keys for each service.** Most services count the limit for your whole account and not for each key. So a second key of the same account helps little. Keys from different services help most. Do not open extra accounts only to get around a limit. Many services do not allow that.

**There are two kinds of work.** Smart work is writing and checking emails, answers and advice on a brand. Simple work is reading websites, and in a live call better words or picking the saved answer that fits. For each kind you can choose which service is asked first. The others stay behind it.

### Claude and Muse

[CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) and [CONNECT-MUSE.md](CONNECT-MUSE.md) show each step. The page has the texts to copy.

Claude can think for the app, so the buttons in the app use it. Muse works only from its own side, so the buttons in the app use your free AI keys if you leave that tick on.

### When an AI agent helps you

Claude Code and Muse can also work with the app while you talk with them. They ask you the questions, add brands, read websites and write emails. They use a fixed list of commands. None of these commands can say yes to an email, send it, name a price or agree a meeting. None shows what was said in a call, unless you saved it in a note that is not private. None can send the assistant into a call or tell it what to say.

If an agent saved answers about your company, **Home** tells you. The answers stand at the top of **Ask your Brain**. Read them and change what is wrong. Then press **I read them, they are right**. Until then no email gets a yes, no email leaves, and in a call no saved answer is used. The assistant goes into no call before you read them.

## Step 3: Start finding clients

The page says **Your Brain is set for** and the name of your company. If something is still missing or must change, it says **Almost there** first.

Press **Start finding clients**. **The app searches the internet for new companies** that fit your answers about who you want and where you work. It opens their websites and puts the ones that work on **Brands**. You can also add names or websites there yourself, but you do not need to.

Below the big button you can look first, if you want:

- **Test** and your Gmail address, if you saved an app password. It sends one small email from your account to itself. The Sender does not start before this test has worked.
- **See how it writes.** Press **Write a sample email**. The email goes to an invented brand. It is not saved and cannot be sent.
- **Your helpers, and what each one can do right now.** Each one says if it is ready, and what is missing if it is not. If your answers make simple emails that can never get a yes, the page tells you why. Without an AI the Writer then says **Needs a change**.
- **What you told me.** All your answers, with **Change** next to each one.

If the sample does not sound like you, change your voice or your offer and make another one. When it says "Written by simple text", no AI wrote it and your voice is not in it. Then only a change of your other answers, like your offer, changes the text.

To see this page again, open **Settings** and press **See the short summary**.

## Home

**Home** is the first of the four pages in the menu. The others are **Brands**, **Messages** and **Ask Brain**. Home shows:

- **Your next step**, with one big button. Everything else that waits is behind **What else waits**.
- **Four numbers:** brands found today, messages ready, sent and replies. "Brands found today" counts the brands that came on your list today. Press a number to see the list. **Replies** opens the page where you paste what somebody wrote.
- **Ready for your yes:** up to 3 texts, each with its address and every word.
- **Happening now:** what the app does, in plain words. It renews itself every 3 seconds.
- **Made by Perimystic:** a small card with a link to our website. It comes once a day. Press **Close** and it stays away until tomorrow. The website opens in your browser, and only when you press the link.

Under an email you find three buttons:

- **Yes, send** says yes to exactly this text and this address, and starts the sending if nothing stands in the way. If other emails with your yes wait, the page says how many go out too, and asks you first. If something is missing, like the Gmail test, the yes is saved and the email waits.
- **Edit** opens the words. Save them, and read them once more before your yes.
- **Do not send** puts the email away. It does not go out, unless you bring it back in **Messages** and say yes to it.

A text that cannot get a yes says why, and it has no yes button. The app never sends a message for Instagram or LinkedIn. There the button is called **Yes, I send it myself**. After it you copy the text, and later you press **I sent it myself**.

## Ask your Brain

Press **Ask Brain** in the menu. This is the place to ask about your company, and to tell the app what it does not know yet.

**Ask:** write a question, like "Do we write the script?", and press **Ask**. The app looks in your answers and in your notes on this Mac, and shows where each one comes from. It also finds what it knows about your brands: facts with their page, size, followers, the person, replies, texts with your yes, and the summary of a call. So you can ask "What did they reply?" with the name of the brand. It also knows other words for the same thing, so "Do you record?" finds "We film". If you connected an AI, you can also press **Write a short answer with AI**.

It also answers simple questions about the app, like "How many emails do you send a day?" or "What does a good first email look like?". These answers come from your settings of now and from fixed words of the app, without AI.

**Tell it:** when it does not know something, a box opens on the same page. Write the answer and press **Save the answer**. The Writer and the call assistant can use it from then on. It takes no price there, because an AI may read these answers. For a price, tick **Only for me, never show it to an AI**. Then it becomes a private note.

**Other ways to ask this:** under a saved answer you can write more ways to ask the same question. In a call the assistant says a saved answer without AI only when somebody asks exactly your question, or one of these lines. **Suggest some with AI** writes a few lines for you. Nothing counts before you save it.

**Paste a text about your company:** when you have a text already, like the page About us of your website, paste it here. The AI that you connected looks for answers in it. Each answer shows the words of your text that it comes from, and you save it or say no. The text itself is not kept. It finds no price range, no names and no rules. You type these yourself.

**What your Brain knows** shows how far you are, like "9 of 22 questions answered". It has 22 questions, one on each page. The ones from the start are enough to begin, and your answers from there are already in it.

- **Answer the next question** goes on with the first open one. You can stop at any time.
- **Skip for now** leaves the question open. **Nothing to add** says that it does not fit you, and then it counts as done.
- **See and change your answers** shows all of it in plain words, with **Change** next to each line.
- **Try it** shows one sample line to an invented shop. Nothing is sent and nothing is saved.

| Part | What it asks |
|---|---|
| **Your company** | Name, what you sell, where you work, languages, website and social links |
| **Your offer** | Best offer, who buys, who to skip, the problem of the customer, why you win, proof, price range and money words you never use |
| **How you sound** | Voice, words you like and words you never use, rules, your name and sign-off |
| **Good answers** | Competitors, what people say against it and what you answer, common questions |
| **Calls and limits** | The question at the end, length of the first call, booking link, who we never contact, what only you decide |

### Who uses your answers

| Who | What it uses |
|---|---|
| **Scout** | With an AI: what you sell, who buys, who to skip, the problem, where you work, languages, competitors and who we never contact. It uses them for its advice on a brand. |
| **Writer** | With an AI: nearly all answers, but never the price range. Without one: your offer, one line of proof or why you win, your question and your sign-off. |
| **Auditor** | It always looks for your competitors, the money words you never use and the words you never use. With an AI it also compares the email with your other answers and your own rules. |
| **Meet** | In a call: what you sell, your offer, your proof, why you win, where you work, languages, common questions and answers to doubts. **The call assistant can say these out loud,** so write them the way you want to hear them. Before a call: nearly all answers, on a page that only you see. This needs no AI. |

An email that names a competitor from your list, or holds a money word you ruled out, gets no yes. The check looks for the same words that you wrote, so it can miss other ways to say it.

Your notes are plain files in the `knowledge` folder of your data folder. There are empty ones to fill in, like "My offer". **Ask your Brain** and the helper next to a call can use them. The Writer uses your answers, not these notes. The assistant in a call says nothing from your notes by itself. Your price range and the names on your do-not-contact list are found only for you. They never go to an AI.

## Your first email

1. **Add brands.** Open **Brands**. Paste up to 50 names or websites, one on each line, and press **Add these brands**. The page tells you which lines were not added, and why. Below the box you can add one brand with all details, or many from a CSV file. The file `starter/brands-example.csv` in the app folder shows how such a file looks.
2. **Get facts.** The app reads the website of a brand that you add at once. **Start finding clients** reads the others. Scout also fills in a public email address and the name of the founder, when the website shows them clearly. It never writes over what you typed. It also saves the Instagram name that their website links to. If it is not sure about something, the page of the brand asks you: a name, a website that now leads somewhere else, a shop that looks closed, or a name from your do-not-contact list on their website. Some of these questions stop all writing to this brand until you answer. The app reads a good brand again after some weeks and takes back facts that are not on the website any more. On **Brands** the ones with a reason to write now, like a new product or an open job, stand first. For one brand, open it and press **Let Scout read the website**. You can also write down a fact you saw yourself. Remove each fact that is wrong.
3. **Decide.** Press **Good fit**, **Not a fit** or **Never contact**. With an AI, Scout may tell you if the brand looks like one you want or one you skip. This is only advice. After **Good fit** the app writes the first email by itself, when it knows an address and a fact. The email still waits for your yes. **Never contact** also puts the company on your do-not-contact list.
4. **Add the person.** Write the name and email of the person. Use only an address that they show in public or gave to you.
5. **Write.** Press **Start finding clients** again. It writes the first email to each good brand that has an email address and a fact. For one brand, press **Write a first email** on its page.
6. **Read it.** Press **Yes, send**, **Edit** or **Do not send** on **Home**. Or open **Messages**, where you see all texts and all checks. Change the words there if you want. After a change the Auditor reads the new words by itself. Until it is done, the page says that the Auditor has not read them yet. If the app was busy, press **Ask the Auditor**. Press it again too when you change your answers in **Settings**. Then press **Yes, this exact text**, **Later, put it aside** or **No, do not send it**.
7. **Start the Sender.** **Yes, send** on Home starts it. On the page **Sending** under **More tools**, **Yes to the ticked emails, and send** does the same for many emails with one press. After a yes in **Messages**, press **Start sending**. That button is on Home when an email with your yes waits, and on the page **Sending**. The Sender then sends each email with your yes by itself. This works only after the **Test** of your Gmail account.

## The Sender

You press **Yes, send** on Home, or **Yes to the ticked emails, and send** on its own page. Or you say yes in **Messages** and press **Start sending** once. The Sender does the rest by itself. Its own page is in **More tools** under **Sending**. It sends only the exact text to the exact address you said yes to.

- It sends from Monday to Friday, from 10:00 to 18:00, at most 10 emails a day from one account and 30 in all. You can change this in **Settings**. For a new mailbox, start with 5 to 10 emails a day.
- It waits 3 to 7 minutes between two emails. You cannot change this.
- If you close the app while the Sender is at work, the app asks you first. If you quit anyway, the Sender goes on with the emails you said yes to. While the call assistant is in a call, the app asks you too. If you quit then, it leaves the call and saves the notes.
- Your Mac must be on and online. A closed lid stops the sending.
- Right before each email it checks your yes, the text, the address and your do-not-contact list again.
- After each email it looks into your Sent folder to see that the email is really there.
- If you save a new address for the person, a first email that waits goes to the new address, and you have to say yes again. A follow-up keeps the old address and loses its yes. Say no to it, or save the old address again.
- If you restart your Mac before all is out, open the app and the sending goes on, also on another day. After a stop it does not. Then you have to start it again.
- When the Sender has ended and you say yes to more emails in **Messages**, press **Start sending** again.
- **Stop all email** stops everything until you open email again. The button is in **More tools** under **Sending**.
- One warning from Gmail or Google, or one email that comes back, stops all email. Read the reason and look into your Gmail first. Then press **Open email again**. Emails with your yes then go out again, slowly. The address that came back is not used again. You can save another one, and then the brand can get a new first email.

## Your own words

On **Messages**, open **Use your own words**. There you can write your own subject, first email, follow-ups and message. Write `{name}`, `{brand}`, `{detail}`, `{offer}` or `{sender}` where the app puts in the right words for each company. The app tries your text before it saves it, and says what is wrong. An empty box means that the app writes. Each text still needs your yes.

When a fact behind a waiting email is removed or leaves the website, the email cannot get a yes any more. The app then writes a new one. Words that you changed yourself are never written over.

## Follow-ups and replies

**Follow-ups:** the Writer makes a follow-up 4 days and 11 days after the first email was sent. It looks once a day, while the app is open or when the helper runs. It is always simple text or your own words, also when you have an AI. After your no to one follow-up no other one is made for this email. The Auditor reads it, and each one needs its own yes. You can change the days in **Settings**. If you change or delete the email address of the person, no more follow-up is made.

**Somebody wrote back:** press **Replies** on Home, or open **Settings** and press **Check a text and replies**. Pick the brand and paste what they wrote. All waiting emails and messages to that brand stop. Then the app drafts up to three short answers. If it was busy, press **Draft an answer**. Pick one, change it, copy it and send it yourself. The app never sends an answer. Then press **I answered this**, so the reply does not wait on Home any more.

**You do not know which company it is from:** tick **I do not know the company yet** and save the reply. It waits under **Replies without a company**. Nothing is stopped until you choose the company, so do it soon. Pick it from the list or write a new name, and press **Choose this company**. Then all goes on as if you had pasted the reply for this company. If they said no or stop and you cannot find out who it is, press **Stop all email** first. **Delete this reply** takes it away, and it deletes the older backups too.

Red words above the answers tell you when to be careful. If they clearly say no, want you to stop, are angry or sent an automatic answer, the app makes no draft and shows no copy button. If it may be a no but they also ask something, the red words say so, and you can still get a draft. If they ask about a price, a day or a deal, the drafts of the app agree to nothing. They say that you will come back to them, and one may ask for a call. You decide. The red words come from fixed rules. They can miss something, so always read the reply yourself. If an AI agent wrote answers for your Brain, read them first. Until then the app drafts no answer.

**Before you answer:** press **One page about this brand**. It shows what is saved about them, what you sent, what they wrote and what fits from your own answers. It is only for you and is not sent to anybody. You can print it.

**Somebody said no:** open the brand and press **Never contact**. Then add the name or email under **Do not contact** in **Settings**, so it also counts if you add the brand again.

**Somebody asks you to delete their data:** open the brand and press **Delete this person's data**. This deletes their name, role, email, LinkedIn name and replies, the calls with this brand, the facts that name them, and the emails and messages that did not leave. Of a message that you sent, or that had your yes, only the day stays. Emails that left stay in your data. If they wrote back, the app remembers only that, and it does not write to this brand again. Notes and your do-not-contact list stay too, so look at them yourself. If you shared usage and Perimystic has or may have a copy, the app tells you, and you have to ask Perimystic to delete it.

## Messages for Instagram and LinkedIn

1. Open the brand and save its Instagram name, or the LinkedIn profile name of the person.
2. Press **Write a message**. Read it and change it if you want.
3. Press **Yes, this exact text**. Then the button **Copy the message** is there.
4. Copy it, send it yourself, and press **I sent it myself**. If they answer first, or if you stop the brand first, you can still press it.

A message never names a day, a time, a promise or a deal. Such words may stand there only in your own saved sentences, or when a saved fact says the same. An Instagram name can be on your list only one time.

The app keeps some days between two texts to one company. After an email, or after a message on the other one, a message waits 4 days before you can copy it. A first email waits the same way for your yes after a message. **Go on now** ends the wait. You can copy up to 10 messages a day for each of the two. You change this number under **Use your own words**. **Stop messages** stops all of them at once.

The app never opens Instagram or LinkedIn, and it never sends a message. All messages stand in **Messages** under **Instagram and LinkedIn**. When they say yes to a call, you can copy a second line with your booking link. After a no or a stop this line is gone.

**Check any words:** open **Settings**, press **Check a text and replies**, pick what it is (an email, an answer, a message or a caption) and paste the text. The page says **Do not send** with each reason, or that the fixed rules found nothing. It never says yes for you.

## Work every day by itself

Open **Settings**, then **Work every day by itself**. It is off until you switch it on. Pick an hour. Once a day the app then does this:

- writes the follow-ups that are due and drafts answers to the replies that wait
- looks for clients and reads their websites, like the button **Start finding clients**
- writes the first email to brands that you marked as a good fit
- lets the Auditor read what no AI read yet, and writes simple emails new when an AI is ready again

All of it waits for you. The daily work never says yes, never decides who fits and never sends an email that has no yes. If the Mac was off at that hour, it does the work later on the same day. If there was no internet, it tries again after half an hour, at most three times a day. It asks an AI at most 80 times a day by itself, so your free limits also last for you. While it works, **Home** has the button **Stop the daily round**.

If you picked Claude, there is one more tick. Only with it may Claude help in the daily work. It uses your Claude plan.

**Also work while this window is closed:** with this tick, macOS starts a small helper after you log in, and then every half hour. It does the daily work, the backup, and it goes on with sending that you started. It opens no window. If you stop everything with `./sales-sq stop`, it does nothing more until you open the app again. macOS keeps such a helper out of the folders Documents, Desktop and Downloads. So if the app folder is in there, move it to your home folder and run `Install.command` there. The page tells you if the helper never started.

## Each day

1. Start the app. **Home** shows **Your next step**.
2. Read the new emails. Press **Yes, send**, **Edit** or **Do not send**.
3. The Sender sends the ones with your yes by itself.
4. Look into your Gmail. Press **Replies** on Home and paste each reply there.
5. Press **Start finding clients** when you want more brands, or let the daily work do it. You can also add names or websites yourself on **Brands**.

Open **Settings** and press **What runs now** to see what each helper does right now. The page renews itself every 2 seconds while you see it. It warns you when something seems stuck.

## The call assistant

The app can send an AI assistant into your Google Meet call. It comes in with its own name, talks with a voice of your Mac, answers simple questions and writes down what is said. You find it in **More tools** under **Call assistant**. In a few places the app calls this page **Meet**.

**We tested it only on a pretend Meet page on our own Mac.** We did not test it in a real call, with a real Google account or with a real client. So make a test call with yourself first, before a client hears it.

### Before the first call

1. **Get the parts.** Press **Get the parts**. The app downloads about 180 MB of free programs into the app folder. You need Google Chrome and macOS 13.5 or newer. [INSTALL.md](INSTALL.md#the-parts-of-the-call-assistant) has the details.
2. **Get a Google account for it.** Google Meet lets it in only with an account. Best is a second, free one, and not your own. Give it a clear name, like "Assistant of Robin", because the others see this name. Google may block or limit an account that a program uses. Then you do not lose the one that you need.
3. **Sign it in.** Press **Sign in**. A new Chrome window opens on the page of Google. It is your normal Chrome, but with an empty profile of its own. Type the password there. The app never sees it. Then quit this Chrome with Cmd+Q and press **I signed in**. If the sign-in did not work, the app finds out only at the first call, and tells you then.
4. **Make a test call.** Open Google Meet yourself and start a call. Paste its link into the app and send the assistant. Say hello, ask a question, and ask for a price.

**Try it: what would it say?** Before a call you can write what a client may ask. The page shows the words that the assistant would say and where they come from. Nothing is said out loud and nothing is saved. If you connected an AI, it may pick a saved answer here too, like in a call.

The assistant also needs your answers from [Ask your Brain](#ask-your-brain). If an AI agent wrote answers that you did not read yet, the assistant goes into no call.

### Send it into a call

1. Open **More tools** and press **Call assistant**. Pick the brand and paste the Google Meet link. It looks like `https://meet.google.com/abc-defg-hij`.
2. Pick how it talks, see [below](#how-it-talks). You can also open **Extra answers only for this call** and write up to 10 lines, like "question = answer". It says them word for word in this call only. A price, a day or a promise is not taken there. Then press **Send the assistant into the call**.
3. Its own Chrome window opens and asks to come in. Leave this window open. In Google Meet, press **Admit**. It waits up to 10 minutes for this.
4. It says its first words. This takes about 20 seconds. You can read them before: press **Read its first words**. It says that it is an AI assistant and not a person, that it writes down what is said, that only you decide prices, days and deals, and that it leaves if somebody does not want this. Until it has said all of this, it writes nothing down. If somebody talks over it, it goes on by itself in a quiet moment, with the sentence that was cut. If somebody says "Stop" and it stays silent, press **Let it talk**. Then it says these words again. When somebody new comes in later, it says again what it is.
5. When the call is over, the assistant leaves by itself. It also leaves when it was alone for 3 minutes, and after 2 hours at the latest.

Your Mac has to be on and online, and the app has to be open. When you close the app, the assistant leaves the call. It can be in one call at a time.

### You are in charge

These buttons stand on top of the page while it is in the call. Each one works at once and needs no AI.

| Button | What it does |
|---|---|
| **Mute it** | It is silent, but it still writes down what is said. **Let it talk** ends this. |
| **Stop talking now** | It stops in the middle of the sentence. After that it can answer again. |
| **I take over** | It is muted, and its picture in the call says that you speak now. You can also say "I take over" in the call. This works only when your name in Google Meet is the whole name that you gave the app, not only your first name. |
| **Leave the call** | It leaves at once. |

On every other page of the app a bar on top shows that it is in the call, with **Mute it** and **Leave the call**.

Everybody in the call can also say "Stop" while it talks, or just talk over it. Then it stops talking. It can miss a word, so the buttons are the sure way.

Somebody can also mute it in Google Meet. Then it stays silent until you press **Let it talk**.

**Say this for me:** type your own words, and it says exactly these. Here you can name a price or a day, because you decide it.

### How it talks

| | What it does |
|---|---|
| **By itself** | It answers simple questions with your saved answers. |
| **Asks me first** | Each answer waits on the page. It speaks only after you press **Yes, say this**. |
| **Only listens** | It only writes down what is said. |

You can change this in the middle of a call. Its first words come with all three. When somebody asks if it is an AI, it tells the truth with all three. When somebody does not want it there, it leaves with all three. While it is muted it says nothing at all, but it still leaves.

**"Hello, wake up":** when more than one other person is in the call, it answers only after somebody says "Hello, wake up" and then the question. After an answer the same person can go on for 10 seconds without these words. **You count too.** So in a call with you and one client it waits for "Hello, wake up".

### What it says, and what it never agrees to

By itself it says only two kinds of words: your own saved answers, word for word, and a few fixed lines of the app, like "I do not know that. I wrote it down, and I pass it on to Robin." If you connected an AI, it may only pick which saved answer fits. It writes no word that the assistant says by itself.

**It never agrees to a price, a discount, a budget, extra work, a day, a time, a deal or a promise.** It says that only you decide this, and the question stands on the list **You decide this**. You cannot switch this off. Fixed rules find these questions. They can miss an unusual one, and then it can still say only a saved answer or a fixed line. So do not write into your saved answers what it may not say.

With **Asks me first**, an AI may also write a suggestion. The assistant says it only after your yes to exactly these words.

When somebody says that they do not want an AI, a recording or notes, it says goodbye and leaves. When it is not sure, it asks "Do you want me to leave the call?", and a yes is enough. If they want their words deleted, press **Delete this call**.

A question that it could not answer stands under **Still open**. Press **Tell your Brain the answer** there and write it down. The assistant can use it at once.

### After the call

The app saves the notes by itself, as a private note: all lines, what you have to decide and what is still open. No AI agent gets this note, and no AI reads the call by itself. Press **Look at the notes** to read it. **Delete this call** deletes the lines and this note. If you changed the note, or saved one yourself, that one stays.

**Tell your Brain what they asked:** each question without a saved answer stands on the page of the call. Write your answer and press **Save this as my answer**. If you answered it yourself in the call, your words are filled in already. Home tells you about these questions for 14 days, or until you press **Not now**.

**A summary with AI:** press **Write a summary with AI** below the notes of a call. Only then the lines go to the AI that you connected. You get a short draft: what it was about, what they want, their budget and day in their own words, who says yes on their side, what nobody said yet, and what may come next. The app checks each piece against the lines and drops what nobody said. Nothing in it is agreed. Read it, change it and copy it yourself. When they said an email address, **Use this contact** opens the brand with the address filled in, and only your button there saves it.

The button is not there when somebody did not want, or maybe did not want, an AI in the call, or when nobody told them that an AI may read parts of it.

**Before the next call** with the same brand, your notes for it show the last calls. Only you see them.

### What the call assistant cannot do

- It works only with Google Meet. For Zoom, Teams or the phone use the helper below.
- It reads the captions of Google Meet. They can be wrong, and then the notes and the answers are wrong too. If the captions stop, a Mac with macOS 26 or newer can write the words down by itself. We did not test this in a call with real sound.
- It works in English. In Hindi, also in English letters, it knows only a few words: a stop, a no to the AI or the notes, "are you a robot", a price, a day and a deal. It can also say an answer that you saved in Hindi, when they ask exactly this question. Its other lines are in English. The captions of Google Meet write down one language, and in an English call they often write Hindi wrong. We did not try it with real Hindi speech.
- Under **Meet options** you can pick what they speak: English, Indian English or Hindi. With the last two the assistant asks Google Meet for these captions. If it does not find this setting in Google Meet, the captions stay as they are. We tried this only with pretend buttons, never in a real call.
- For Hindi letters it uses a Hindi voice of macOS. You can add one in **System Settings**, under **Accessibility**, then **Spoken Content**. Without one the English voice tries.
- It never comes in as a guest. If Google wants a new sign-in, it stops and tells you.
- Google Meet can change, and Google may block or limit the account. Then the assistant may not get in. The app also starts its Chrome without the usual sign that a program steers it. Read the rules of Google and decide if you want this.
- It reads no chat and shows no slides.
- It cannot see if the laws of your country allow it.

**Check the law first.** The rules about recording a call, writing it down and using an AI in it are not the same in each country. Often everybody has to say yes before. This is your job, and it can be more than the first words of the assistant.

## The helper next to a call

This is for Zoom, Teams, the phone, or when you want to speak yourself. It reads or hears what they say and suggests what you can answer. You decide, and you say the words.

1. Open **More tools** and press **Call assistant**. Open **Or use the helper next to the call, for Zoom, Teams or the phone**. Pick the brand. If you have a call link, paste it. Then press **Start the call helper**.
2. Tell everybody in the call that an AI helper reads or listens along. The page has the words for it. Then press **I told them**.
3. Add what they say. Type it or paste it, also many lines at once. You can click into the box and use the dictation of your Mac. Or press **Start listening**, see below.
4. When it is a question, a worry or a wish, a suggestion stands there at once. It comes from your saved answers and notes. When the app has no answer, it says so, and suggests that you come back to them on this.
5. Press **Yes, I will say this**, or change the words first. Then say it, or press **Copy** and paste it into the chat of the call. Press **I said it** after that.
6. Press **End the call**. Your notes wait there, with what was said, what you have to decide and what is still open. Change them and press **Save the note**.

The first suggestions come from this Mac, without AI. If you connected an AI, a second suggestion with better words may come a few seconds later. You do not have to wait for it. For this, single lines of the call go to that AI, but only after you pressed **I told them**. See [PRIVACY.md](PRIVACY.md#what-an-ai-sees-of-a-call).

**The Brain never agrees a time, a price or a deal.** When they ask for a price, a discount, a day, a time, a deal or a promise, it only suggests that you will come back to it. It asks no AI and puts it on the list **You decide this**. You cannot switch this off. It can miss something, so read each suggestion before you say it.

### Let this Mac listen

The microphone works only after you pressed **I told them**. macOS asks you for two permissions the first time: the microphone, and speech recognition. You can take them back in **System Settings**, under **Privacy & Security**.

It understands only English, and this Mac turns the words into text by itself. If the page says that this Mac cannot do that yet, open **System Settings**, then **Keyboard**, and switch on **Dictation** with English.

It hears the room and not the call itself. So use the loudspeaker, because with headphones it hears only you. It cannot know who speaks, so these lines are called "Heard". It stops when you leave the page. If the page says that this window cannot listen, type or paste.

### What the helper cannot do

- It says nothing itself, and it types nothing into the call.
- It gets no sound through the call link. The link only opens the call in your browser.
- **We did not test it in a call with a real client,** and we did not test listening with a real call.

### Before and after the call

- **Before a call** makes a short page about them, from your saved facts, their last reply, your answers and your settings. It also shows your price range, so do not send it to anybody.
- **After a call** saves your notes. The notes of the call assistant are saved already. A note is private when the tick is on, and then it never goes to an AI. The note holds what was said in the call, so without the tick an AI or an AI agent can see that. If you pick the brand, a short thank-you draft waits for you there. It holds nothing from your notes. You copy it and send it yourself.
- **Finished calls** keeps the lines of each call until you press **Delete this call**. A note that the app saved by itself goes with it.

**Meet options** are only settings: the kinds and lengths of your calls, how you meet, your booking link, your days and times, who joins, your own questions, the page for notes and the thank-you draft. The app does not write your days and times to other people, and it does not look into your calendar.

## More settings

**Settings** stands small at the bottom of the menu. Some messages in the app still call it "Set up". There you can also change:

- the size that fits you: the smallest and biggest yearly revenue of a brand, the currency (the app reads $ alone as USD, and you can correct it on the page of the brand), and if the Writer waits when a brand is too small, too big or not known
- if you want to look at Instagram and write down the followers before the Writer starts
- the last lines of your emails
- the fewest and most words in an email
- words you never use
- price sentences you allow. The app stops every other price that it finds, but it can miss an unusual one.
