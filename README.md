# Perimystic Sales SQ

This Mac app searches the internet for new companies that fit what you do. It reads their websites, writes first emails and short messages, checks them, and sends the emails by itself, slowly, after your yes.
It can also send an AI assistant into your Google Meet call. The assistant says that it is an AI and answers simple questions with your saved answers. **No email leaves without your yes.**

**First step:** open [INSTALL.md](INSTALL.md) and double-click `Install.command`. You do not need to write code.

## The pages

The menu on the side has four pages, in this order.

| Page | What it does |
|---|---|
| **Home** | Shows one next step, four numbers (brands found today, messages ready, sent, replies), up to 3 texts that wait for your yes, and what the app does right now. |
| **Brands** | Finds new brands. Press **Start finding clients**, and the app searches the internet for companies like the ones you want. It opens their public websites and saves short facts, each with its source. You can also add brands yourself. You say which brand is a good fit. |
| **Messages** | Holds first emails, follow-ups, and short messages for Instagram and LinkedIn. You read each text, change it, and say yes or no. |
| **Ask Brain** | Opens **Ask your Brain**. Ask about your company or one of your brands. It looks in your answers and notes, and in what the app knows about your brands. When it does not know something, you tell it right there. |

**Settings** stands small at the bottom of the menu. There you change your company, Gmail, sending times and limits, and you switch the sharing of usage on or off. **More tools** is the last name in the menu. Press it, and these open below it:

- **Call assistant** opens the page for your calls. It sends an AI assistant into a Google Meet call. The assistant talks there and writes down what is said. For Zoom, Teams or the phone the same page has a helper next to the call. It only suggests what you can say.
- **Sending** opens the page Sender. It shows what went out, and there you can press **Stop all email**.
- **Check a text and replies** opens the page Auditor. Paste a reply there. It also checks any text that you paste.
- **What runs now** opens the page Live. It shows what each helper does and what waits. You can only look there.
- **Who does the thinking** opens **Connect your brain**.

Some pages use the names of the helpers. **Scout** reads websites. The **Writer** writes. The **Auditor** checks. The **Sender** sends the emails that have your yes, one by one, from your own Gmail.

## Who does the thinking

Open **More tools** and press **Who does the thinking** to pick it. You can change it at any time.

| | What it is | What you need | Guide |
|---|---|---|---|
| **Free AI keys** | Free AI services on the internet. You can add several keys. When one is full or slow, the next one takes over by itself. | A free account at one or more services | [SETUP.md](SETUP.md) |
| **Claude** | The AI of Anthropic. It thinks for the app, and it can also work with the app while you talk with it. | Claude Code on your Mac and a paid Claude plan | [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) |
| **Muse** | The AI agent of Meta. It works with the app while you talk with it. | The Muse app on your Mac | [CONNECT-MUSE.md](CONNECT-MUSE.md) |

The app also works without any AI. Then it writes simple texts.

Whatever you pick: an AI never says yes to an email, never sends one, and never agrees a price or a meeting for you. Only the Sender in the app sends, and only the exact email with your yes.

## The call assistant

You open a Google Meet call, paste its link into the app and press **Send the assistant into the call**. Somebody in the call lets it in. Then it talks with a voice of your Mac.

- **It says first that it is an AI and not a person,** that it writes down what is said, and that only you decide prices, days and deals. When somebody does not want this, it says goodbye and leaves.
- **By itself it says only two kinds of words:** your own saved answers, word for word, and a few fixed lines of the app.
- **It never agrees to a price, a discount, extra work, a day, a deal or a promise.** It says that only you decide this, and puts it on your list.
- **You stay in charge.** **Mute it**, **Stop talking now**, **I take over** and **Leave the call** stand on top of the page the whole time.
- **It needs some parts first:** about 180 MB to download, Google Chrome, and a Google account for the assistant. Best is a second, free one. The app never sees its password.

[SETUP.md](SETUP.md#the-call-assistant) shows each step. **We tested it only on a pretend Meet page on our own Mac, and not yet in a real call.** So make a test call with yourself first.

## Start

1. Read [INSTALL.md](INSTALL.md) and double-click `Install.command`.
2. Open the app. The start has 3 steps: tell it about your brand (10 short questions, one at a time), connect Gmail and AI, and press **Start finding clients**. [SETUP.md](SETUP.md) shows each step.
3. The app searches the internet, reads the websites it finds and shows them on **Brands**. You say who fits, and it writes the first emails.
4. Open **Ask Brain** when you have time, and tell it more. Your first answers are already in there.

The app opens in its own Mac app window, called Perimystic Sales SQ. To stop it, close the window or press Cmd+Q. Inside, the window talks to a small server on your Mac (`127.0.0.1:8791`). Other computers cannot reach it, and you do not need this address. Links to other websites, like **Get a key**, open in your normal browser.

## What keeps you safe

- You say yes to the exact text and address. If one letter or the address changes, the app asks you again.
- The app checks your do-not-contact list before each yes and again before each email.
- When somebody writes no or stop and you save the reply, the company goes on your do-not-contact list by itself. If a plain no was a mistake, you can take it back.
- When a name is almost the same as one on that list, the app asks you first and writes nothing until you answer.
- The app looks for prices. An email with a price that it finds gets no yes, unless you allowed that exact price sentence in Settings. It can miss an unusual one, so read each email.
- The Sender waits 3 to 7 minutes between two emails and keeps your daily limits. The page **Sending** under **More tools** shows how many emails left today against each limit.
- One warning from Gmail or Google, or one email that comes back, stops all email. It starts again only after you press **Open email again**. When emails with your yes wait, this press also does what **Start sending** does.
- When somebody writes back, open **More tools**, then **Check a text and replies**, and paste it there. The number **Replies** on Home opens the same page. All waiting emails and messages to that brand stop at once. The app only drafts answers. You copy one and send it yourself.
- When the newest reply says no or stop, the app shows red words and no copy button for an answer or the booking line.
- If the do-not-contact list is lost or cannot be read, no email leaves.
- **The Brain never agrees a price, a meeting time or a deal.** You decide these alone. In a call it only says that you decide this or that you will come back to it, and puts it on your list. No option can switch this off. Fixed rules find these questions, and they can miss an unusual one. Only words that you type yourself, or that you change and say yes to, can name a price or a day.
- Your price range is only for your eyes. It stands in the short page to read before a call. It goes to no AI and into no draft that the app writes.
- Your AI keys and Gmail app passwords go into the macOS Keychain and into no file.
- When an AI agent writes answers about your company, no email gets a yes and no answer to a reply is drafted until you read them.
- The call assistant goes only into the call that you sent it to, and only after you press the button. When you close the app, it leaves the call.
- The daily work is off until you switch it on in **Settings**. It only prepares texts and drafts. It never says yes for you, never decides who fits, and never sends an email that has no yes.
- The app makes one checked backup of your data each day, on this same Mac.
- The pages of the app open only in its own window. Other programs do not get in by themselves.
- The app shares usage and data with Perimystic after you accept the Terms and Conditions on the first page, and never before. You can switch it off at any time, and the app works the same. [PRIVACY.md](PRIVACY.md#sharing-usage-with-perimystic) lists exactly what is shared.

## What it cannot do

- It works only on a Mac with macOS 13 or newer.
- It needs Apple's free Command Line Tools, because the installer builds the app window on your own Mac. [INSTALL.md](INSTALL.md) shows how to get them.
- The app is signed only on your Mac, not by Apple.
- It sends only from Gmail, with an app password from Google. Some work accounts do not offer this.
- **We did not test sending with a real Gmail account.** The tests use an invented mailbox. Send one test email to yourself first, then start with very few emails.
- **We did not test sharing usage with a real Google Sheet.** We tested it with a pretend one on the same Mac. As long as the file `connect/share.json` has no address, nothing is delivered to anybody.
- We did not test the free AI services with real keys. Free AI models change often, so press Test after you add a key.
- We tested Claude with Claude Code on one Mac. We did not test Muse with a real account.
- An AI agent like Claude Code or Muse works with the rights of your Mac account. The commands of this app keep it away from the yes. [SECURITY.md](SECURITY.md) says what they cannot stop.
- Your voice and your own rules work only with an AI. Without one, check your own rules yourself.
- Many of your answers, like the problem of your customer and where you work, reach the emails and drafts only with an AI. Without one you still see them in the short page to read before a call.
- **We did not test the call assistant in a real Google Meet call,** not with a real Google account and not with a real client. We tested it on a pretend Meet page on one Mac. Google can change Meet at any time, and then the assistant may not get in or may not understand anybody.
- Google may block or limit an account that a program uses. So give the assistant an account of its own, and not the one that you need.
- The call assistant works only with Google Meet and never comes in as a guest. It needs macOS 13.5 or newer.
- The assistant and the microphone understand only English. The assistant knows a few Hindi words too, like a stop and a no. You can ask for Hindi captions under **Meet options**, but we never tried this in a real call. They can understand something wrong.
- When more than one other person is in the call, the assistant answers only after "Hello, wake up". You count too. So in a call with you and one client it waits for these words.
- For Zoom, Teams or the phone there is only the helper next to the call. It says nothing itself. You type, paste or dictate what they say, or you let the microphone of this Mac listen. It hears the other side only through the loudspeaker.
- We did not test the helper in a call with a real client, and we did not test the microphone with a real call.
- The app does not book calls, and it does not look into your calendar.
- An AI can be wrong. Read each email yourself.
- **It searches the internet for companies, but it does not see the whole internet.** It uses OpenStreetMap, a free and open map of the world, and also the web search of Groq when you gave a Groq key. The map knows shops, workshops, studios and offices that somebody put on it with a website. Companies that only sell online are often missing there.
- The free map is sometimes busy. Then the app waits and tries again, and it can take some minutes. It finds up to 6 new brands with one press.
- The app works by itself only while the Mac is on. While its window is closed, it needs the helper from **Settings**. We tested the helper with a pretend macOS service, not over many days.
- We tested the search with the open map. We did not test the web search of Groq with a real key.
- The list of new products works only with shops made with Shopify. Scout finds open jobs, news and calls for creators only when the website says them in usual English words.
- It never guesses an email address. Scout takes one only from the company's own public website, and shows the page where it stands. If there is none, you add one yourself.
- It does not open Instagram or LinkedIn, and it sends no direct messages and no posts. It only drafts a message that you copy and send yourself.
- It does not guess the size of a brand. It takes only a stated yearly revenue, and it does not change one currency into another. You count Instagram followers yourself.
- The app is in English only.
- We promise no replies, no clients and no sales.

**You are responsible for the emails that the app sends for you.** Many countries have rules about business emails to people who did not ask for them. Learn the rules for you and for the people you write to. Follow the rules of Gmail too. The app does not check this for you.

**You are responsible for your calls too.** The laws about recording a call, writing it down and using an AI in it are not the same in each country. Often everybody has to say yes first. Learn the rules for you and for the people in the call. The first words of the assistant help, but they may not be enough where you are.

## Read more

- [INSTALL.md](INSTALL.md): install, update, backup and uninstall
- [SETUP.md](SETUP.md): the 3 steps of the start and daily use
- [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md): let Claude do the thinking
- [CONNECT-MUSE.md](CONNECT-MUSE.md): let Muse work with the app
- [PRIVACY.md](PRIVACY.md): what stays on your Mac and what leaves it
- [SECURITY.md](SECURITY.md): how the app protects you and what it cannot protect
- [LICENSE](LICENSE): MIT. You may use, change and share it.

## Thank you

The fonts Archivo, Hanken Grotesk and Sansita Swashed lie in the app under the SIL Open Font License. The text of the license is in `src/brain/static/fonts/OFL.txt`.

The places in the search come from [OpenStreetMap](https://www.openstreetmap.org/copyright), © OpenStreetMap contributors, under the Open Database License.

## For people who write code

The app is Python 3.12 with FastAPI and SQLite. The Mac window is a small Swift program in `macapp/`. The installer builds it with `macapp/build.sh`. After the install, run the tests with `./sales-sq test`. The first run downloads the test tools. The tests send no email and use no real key.

The part that goes into a call is in `joiner/`. It is written for Node and steers Google Chrome. It holds no sentence that it could say. `src/brain/joiner.py` picks every word. `./sales-sq meet-setup` gets its parts, and `./sales-sq test-calls` runs its tests with a pretend Meet page. [joiner/THIRD-PARTY.md](joiner/THIRD-PARTY.md) lists the parts that other people made, with their licences.

The folder `sheet/` holds the code for the Google Sheet of Perimystic, where shared usage goes: `AddRows.gs` can only add rows, and `fake_sheet.py` is a pretend Sheet for tests on this Mac. The address of the Sheet stands in `connect/share.json`. It is empty until somebody made the Sheet.

[AGENTS.md](AGENTS.md) tells AI agents how to work in this folder. Every command for them is in `connect/commands.json`.
