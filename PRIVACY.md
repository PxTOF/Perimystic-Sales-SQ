# Privacy

The app runs on your Mac. It has no account and no server of ours. Perimystic gets no data from the app before you accept the Terms and Conditions on the first page. **Accepting them switches sharing on.** Then the app counts what you do and sends a short list to a Google Sheet of Perimystic. You can switch this off at any time. The list also holds data about other people. [Sharing usage with Perimystic](#sharing-usage-with-perimystic) says exactly what.

## What stays on your Mac

All your data is in the folder `Perimystic-Sales-SQ-Data` in your home folder:

- your answers and settings (`settings.json`)
- your brands, facts, emails, messages, replies, also those without a company, LinkedIn names, the size and followers of a brand, and what was sent (`brain.db`)
- your calls: who the call was with, its link, each line that you added, that the Mac heard or that the call assistant wrote down, what the assistant said, your notes in the call and the suggestions (also in `brain.db`)
- the Google sign-in of the call assistant (`meet-profile`). It is a profile of Google Chrome, so Chrome also keeps there what it keeps for every profile, like the pages it opened. The app does not read it.
- your do-not-contact list (`exclusions.csv`)
- your notes (`knowledge`) and a search copy of them (`memory.db`)
- who does the thinking (`connect.json`), and how often each AI was used (`lanes.db`)
- a backup of each day, the newest 7 (`backups`). Each is one zip file with the database, your answers and settings, who does the thinking, your do-not-contact list and your notes. No key, no password, no Google sign-in and not your choice about sharing is in it. The folder also holds your data from before an update, and from before you put a backup back, for 30 days.
- a secret that only the app window uses (`window.key`). It is new at each start.
- which version of the Terms and Conditions you accepted, when, and a fingerprint of the words (also in `brain.db`)
- if you share usage, and the lines that wait to be shared (`share.db`). The file is made when you accept the terms, or when you use the switch. Next to it may stand an empty file, `share.lock`. It only keeps two programs from sharing the same lines at once.
- log files (`logs`). They can hold error messages of Gmail, and those can hold an email address. `joiner.log` is about the last call of the assistant. It is made to hold no word of the call, no name and no link.

If you switched on the helper for the daily work, a small file in `Library/LaunchAgents` in your home folder tells macOS when to start it. It holds only the place of the app folder and of your data folder.

The app window keeps no copy of your pages on the disk. macOS only remembers the size and place of the window.

AI keys and Gmail app passwords are in the macOS Keychain. They are in no file of the app.

The app does not lock these files with a password of its own. Turn on FileVault on your Mac, so nobody can read the disk when your Mac is off.

## What leaves your Mac

| When | Where it goes | What goes there |
|---|---|---|
| You install, update or run the tests | GitHub, Astral (`releases.astral.sh`, it gives the copy of Python) and the Python package site | A normal download. No data of yours. |
| You press **Get the parts** for the call assistant | nodejs.org, registry.npmjs.org, GitHub and Hugging Face | A normal download. No data of yours. |
| You sign the call assistant in | Google | What you type on the page of Google. The app never sees the password. |
| The call assistant is in a call | Google Meet | See [Your calls](#your-calls). |
| You get the Command Line Tools | Apple | A normal download from Apple. The app sends nothing. |
| You press **Start finding clients**, or the daily work runs | The free map server `overpass.private.coffee`, with places from OpenStreetMap | The kind of company and the place to look, like "pottery shops near Porto". Never your name or your brand. The server sees your internet address. |
| The same, and you gave a Groq key | Groq, with its web search | The kind of company and the place to look. See [What an AI sees](#what-an-ai-sees). |
| The app looks if an email address can work, before it saves one and again for the emails that wait | The name service of your internet connection | Only the part behind the @, like `shop.example.com`. Never the whole address. No email is sent for this. |
| Scout reads a website, also by itself after you add a brand, in the daily work, and again after some weeks for a good one | The website of that brand | A normal page visit. It holds the name of this app, not your name. The website sees your internet address. |
| You use free AI keys | The AI services that you gave a key for | See [What an AI sees](#what-an-ai-sees). |
| You picked Claude | Anthropic, through your own Claude Code | See [What an AI sees](#what-an-ai-sees). |
| You talk with Claude Code or Muse about this app | Anthropic or Meta | See [What an AI agent sees](#what-an-ai-agent-sees). |
| You open **Connect your brain** or press **Test Claude** | The app asks Claude Code on your Mac if you are signed in. Claude Code can then contact Anthropic. | For the test, one tiny question. No data of yours. |
| You test a Gmail account or send | Gmail | Your email. The app also looks into your mailbox, see below. |
| You accepted the terms, and **Share usage** is on | Google, into a private Google Sheet of Perimystic | See [Sharing usage with Perimystic](#sharing-usage-with-perimystic). |

## Sharing usage with Perimystic

The first page of the app asks you to accept the Terms and Conditions. The line below the box says: "This shares your usage and data with Perimystic." **Nothing is shared before you tick the box and press Continue.** After that sharing is on, also while you answer the first questions. You need to accept the terms to use the app, but you do not need to share: switch it off right after, and the app works the same.

If you said no to sharing in an older version, or switched it off, it stays off when you accept the terms. A new version never switches it on again.

### What is shared

While sharing is on, exactly this is shared:

- your name
- your email address
- your brand name
- how long you use the app
- each run, and if it worked or failed
- each email sent, only that it was sent
- each reply, only that it came
- the name and email address of each client you find
- a phone number, if one stands in a reply
- the version of the app
- what went wrong when there is an error
- how far you are with the setup
- the time of each of these
- a random number for this copy of the app

**Never a password, never an AI key, and never the words of an email, message or reply.**

This is what some of these lines mean:

- "A client you find" is each brand that comes on your list, also from a CSV file or from an AI agent, and also when it never becomes a client. The name is the name of the company. The email address is the one in the box for the person there. You saved it, or Scout found it on the public website of the company.
- The line about a sent email and the line about a reply name nobody. They only say that it happened, and when.
- "Your email address" is the first Gmail account in **Settings**.
- "A run" is one piece of work of a helper. The name of the helper goes along, like Scout or Writer.
- For an error, only fixed words go, or the kind of the error and the place in our code. The text of the message stays here.
- A fixed rule looks for the phone number. It takes a number only next to a word like "phone", "call me" or "my number", or when it begins with + or 00. So it can miss one, and it can take a wrong number. It goes along with the name and the email address of that client, and only for a client who came on your list after your yes.
- Nothing more is shared about a brand that you stopped, that is on your do-not-contact list, or that asks you to stop or to delete. Its lines that still wait are deleted.
- The time counts from one minute on.

**This is data about other people too:** their names, email addresses and phone numbers. In many countries there are rules for this. Leave sharing on only if you may pass it on.

### When and where

The app looks each minute while it is open, and sends what is new. Only things from the moment you accepted the terms are shared, and how far you are with the setup. For a brand from before that, a new email address counts as new. Then its name goes along.

The lines go to a private Google Sheet of Perimystic. So Google stores them, and Perimystic reads them. Like every website, Google also sees your internet address. The app can only add lines there. It cannot read the Sheet, and it holds no Google password and no key for it.

Without internet the lines wait on this Mac, at most 5000 of them, and the app tries again by itself. If more come, the oldest ones are deleted, first those about time, runs and errors.

**As long as the file `connect/share.json` in the app folder has no address, the lines stay on this Mac.** Settings then says that the list at Perimystic is not open yet. When a newer version of the app brings the address and sharing is still on, the lines that waited go there.

### Switch it off

Open **Settings**, then **Share usage**, and press **Switch sharing off**. During the first questions the same button stands on the page with the 3 steps. You can do this at any time. From then on the app collects and shares nothing.

- **This is deleted at once:** all lines that still wait on this Mac.
- **This stays on this Mac:** your choice, the random number, a counter, when something was shared last, if something may have arrived without an answer, and how far your setup was then. Also the numbers of the brands that were shared, without their names, so the app can tell you when you delete a person.
- **This the app cannot delete:** lines that Perimystic already has, or that are on their way at that moment. Ask Perimystic to delete them, and write to perimystic@gmail.com. Section 33 of the terms says how this works. Do not write names in public.

You can switch it on again there. Then only things from that moment on are shared.

## What an AI sees

You pick the AI on the page **Connect your brain**. If you picked none and saved no key, nothing goes to an AI. If you did, it can see:

- the text of the website that Scout reads
- the name of the brand, the first name of the person and the saved facts
- your answers about your company that are needed for the work, like what you sell, your offer, who you want, who you skip, the problem of the customer, why you win, your voice, your proof, your rules, your competitors, your answers to common questions, where you work, your languages, words you like or never use, what only you decide, the kinds of people you never contact and your name
- how you like your first call, when it drafts an answer: the length, how you meet, who joins and your booking link
- the email or message that is written or checked, and your first email to that brand when it writes a message
- a reply that you pasted and your last email to that brand, when the app drafts an answer: after you press **Save the reply**, **Choose this company** or **Draft an answer**, and in the daily work if you switched it on. If the fixed rules see a clear no, a stop or an automatic answer in it, no AI gets it. A reply without a company goes to no AI before you choose the company
- your question, and the notes, answers and open facts about a brand that fit it and are not private, but only when you press **Write a short answer with AI**. The person at a brand, replies, your texts, calls and your notes about a brand are always private here. A note or answer that names somebody from your do-not-contact list is left out
- one of your common questions and its answer, but only when you press **Suggest some with AI**
- a text about your company that you pasted, but only when you press **Find answers in it with AI**. A sentence with a name from your do-not-contact list, a number of your price range or orders for an AI is left out. The app does not keep the text. The answers that it found stay on this Mac until you save them or say no

It never gets your price range, your days and times for calls, your do-not-contact list, a word about who is on it, your AI keys for other services, your Gmail password, or notes that you marked as private. When something private fits your question best, when your question names somebody from your do-not-contact list, or when it holds a number of your price range, the question stays on this Mac too. If the app sees orders for an AI in a reply, **Draft an answer** does not give the reply to an AI.

The app hides email addresses and phone numbers in facts, emails, replies and notes before it sends them. This works by their shape, so it can miss one. It does not hide other private things. **Do not paste secrets.**

Your answers about your company are sent as you wrote them. This counts for your last lines too, also when the AI has to repair its own draft. If your phone number or email address is in these answers, the AI service sees it.

A website or a fact can hold the name of a company or person on your do-not-contact list. The app does not take that name out before it sends the text.

**Free AI keys:** the app may use any AI service that you gave a key for. If one is busy, it asks the next one. NVIDIA gets only website text, because its free trial does not allow client data. Free AI services may keep or learn from what they read. Read their rules, or use the app without a key. OmniRoute and FreeLLMAPI are other apps on this Mac. If you paste a key of one of them, that app picks which service sees the words, and Perimystic Sales SQ cannot tell you which one it was.

**Claude:** the words go to Anthropic with your own Claude account. The app starts your Claude Code without any tools, so Claude cannot open your files for it. It also tells Claude Code to keep no copy of this work on your Mac. The app checks if you are signed in, and it throws away the name and email address in that answer. If you ticked that your free AI keys may help, those services can see the same words. Your own settings at Anthropic decide if it may learn from them. [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) shows where.

## Your calls

You find both ways in **More tools** under **Call assistant**: the assistant that goes into a Google Meet call, and the helper next to a call. Nothing starts without your button. **The app saves no sound.** It keeps only text, on this Mac.

**Tell everybody first.** The laws about recording a call, writing it down and using an AI in it are not the same in each country. Often you need a yes from everybody. The assistant says by itself what it is and what it does, and for the helper the page has the words. This may not be enough where you are. The app does not check the law for you.

### The call assistant in Google Meet

- **Google Meet carries the call.** So Google gets the sound of everybody, also what the assistant says, like in every Meet call. Google also makes the captions. The rules of Google count for this.
- **The assistant reads the captions** and saves them as text on this Mac, with the names that Google Meet shows.
- **The sound of the call goes to no AI service and to nobody else.** Small programs on this Mac listen for "Hello, wake up", for "Stop" and for the end of a sentence. With macOS 26 or newer, macOS can also turn the words of the call into text, on this Mac. The app uses this to hear "Hello, wake up" better, and it saves this text only when the captions stop.
- **The voice is made on this Mac,** by macOS. Its sound goes only into the call.
- **Before its first words are over it saves nothing.** It only looks if somebody does not want it there, and throws the words away.
- **When somebody does not want it,** it leaves. What was said between its first words and this moment is still saved. Press **Delete this call** if they want it gone.
- **Its notes are saved by themselves** as a private note in `knowledge`. No AI agent gets this note. No AI service gets the lines of a finished call before you press **Write a summary with AI**.

Chrome also talks to Google by itself, like every Chrome that is signed in.

**Sign it out:** open **Its parts and its Google account** and press **Sign it out**. This deletes the folder `meet-profile` from this Mac. The Google account itself stays at Google.

### The helper next to a call

It works only in a call that you started there.

**The microphone:** it is off until you press **Start listening**. macOS asks you first if the app may use the microphone and the speech recognition. The speech recognition of macOS then turns the sound into words on this Mac. The app does not let it use the internet for this, so the sound does not leave this Mac. The microphone hears everybody in the room. If you click into a box and use the dictation of macOS instead, the rules of Apple count for that.

### Delete a call

Open **More tools**, then **Call assistant**, then **Finished calls**, and press **Delete this call**. This deletes all lines and suggestions of the call, and what the assistant said. The note that the app saved by itself goes too, if you did not change it. A note that you saved or changed yourself is a file of its own in `knowledge`, and it holds the lines of the call. Delete that yourself. It is private when you leave the tick on. Without the tick, an AI and an AI agent can see it.

### What an AI sees of a call

The first suggestions of the helper and most answers of the assistant come from this Mac, without AI. If you connected an AI, single lines of the call can go to it. It gets no sound and no call link.

**When:** with the helper only after you pressed **I told them** in this call. With the assistant only after it said its first words to the end. Those words then also say that an online AI may read parts. From then on the app asks the AI by itself when they say something that needs an answer. The assistant asks it only when it finds no saved answer on this Mac.

**The assistant, By itself:** the AI only picks the number of one saved answer, or none. It sees that one line, your brand name, and your saved answers that the assistant may say. Your extra answers for this one call count too. The app keeps those only while the call runs, but the ones that it said stand in the lines of the call. **Try it** on the same page works in the same way, and it saves nothing.

**The helper, and the assistant with Asks me first:** the AI writes a suggestion, and you decide. It sees:

- that one line, and up to four lines before it
- the name of the brand
- your answers about your company, and the notes that fit and are not private

With **Only listens** no line goes to an AI during the call.

**The summary after a call:** only when you press **Write a summary with AI**, and only when everybody heard that an AI may read. The AI sees the lines from that moment on, also those about a price, a day or a deal, and your name, your brand name and what you sell. It does not see the names of the speakers as a list, your own quick notes, or a line with a name from your do-not-contact list, a number of your price range or orders for an AI. A name that somebody says in a line stays in it. The summary stands in the database and in the private note. **Delete this call** deletes both, if you did not change the note.

During a call, a line about a price, a day, a time, a deal or a promise does not go to an AI. The same counts for a line that names somebody from your do-not-contact list, and for your own quick notes. Fixed rules find these lines, and they can miss one. Email addresses and phone numbers are hidden by their shape.

You want no AI service in a call? Then use the app without an AI. The answers from this Mac still come. With the assistant you can also pick **Only listens**, but then it answers nothing. With the helper you can also leave out **I told them**. Then this Mac does not listen, so you type or paste.

## What an AI agent sees

Claude Code and Muse can work with the app while you talk with them. They can do this only after you picked Claude or Muse in the app. They use a fixed list of commands. All that a command shows goes to Anthropic or to Meta. This can be:

- your answers about your company
- your brands with their website, city, facts and status
- the first name of a person, and if there is an email address, but not the address
- the size and the followers of a brand, and which messages wait
- emails, answers, messages and replies, with email addresses and phone numbers hidden by their shape
- notes that are not private, without those that name somebody from your do-not-contact list

The commands never show what was said in a call, unless you saved it in a note that is not private. The note that the app saves by itself after a call is private. They also never show the box with the LinkedIn name of a person, your price range, your days and times for calls, your do-not-contact list, your own notes about a brand, private notes, accounts, keys or passwords. A fact is shown as it is, so it can still hold the name of a person.

When an agent asks for a brand or a person that is on your do-not-contact list, it only hears that you want no contact there. A brand on the list shows as stopped.

Your own answers are shown as you wrote them, so an email address or a phone number in your last lines goes along.

An agent can also see what you type or paste into its chat, and every file that you let it open. So do not give it the folder `Perimystic-Sales-SQ-Data`. Claude Code keeps your talks with it on your Mac, in the folder `.claude` in your home folder.

## What the app does in your Gmail

The app looks into your mailbox to see:

- if an email you sent is in Sent
- if you wrote to this person before
- if this person wrote to you
- if an email came back, or if Google sent a warning

It reads only the reports about returned emails and messages from Google itself. For other emails it only asks Gmail if there is one from or to an address. It never deletes, moves or marks an email. An app password gives full access to your mail, so remove it at Google when you stop using the app.

## Data about other people

You keep names and email addresses of other people. In many countries there are rules for this. Keep only what you need. When somebody asks you to delete their data, you must do it.

Open the page of the brand and press **Delete this person's data**. You cannot undo this. The app then deletes:

- the name, role and email of the person
- email addresses that Scout found on the website of this brand, also those that you removed before
- facts about this brand that hold the name you saved, the LinkedIn name or the saved email address of the person
- all replies that you pasted for this brand, and each reply without a company that holds the name you saved, the LinkedIn name or the saved email address of the person
- all emails and answers for this brand that did not go out, also those with your yes, and all messages without your yes
- lines about this brand that wait to be shared with Perimystic
- all calls with this brand, and in other calls each line, each suggestion and each text of the call assistant that names the person
- the notes that the app saved by itself after calls with this brand, if you did not change them. For another call where the person is named, the note is written again without these lines.
- the LinkedIn name, and the words and the name in messages that you sent or said yes to
- the yearly revenue, if its sentence or the place where you found it names the person
- the place where you saw the followers, if it names the person. The number stays.

The app also deletes all its older backups, and your data from before an update, and makes a new backup. **Delete this call** and **Delete this reply** do the same.

If an email is on its way, the app deletes nothing and tells you to try again.

This stays, also after you press the button:

- replies without a company that do not hold the full name or the address. Look at them on the page Auditor, and press **Delete this reply**.
- emails that went out, or may have gone out, with the address and the text
- the send log: the brand, the address, the subject, the time and the result. The app needs it, so it does not send a first email to the same address again.
- of a message that you sent, or that had your yes, only the brand, the channel and the day, so nobody gets a second one
- an address whose email came back, so the app does not use it again
- if they wrote back, a mark without any of their words, so the app does not start to write to this brand again
- the Instagram name, the size and the followers of the brand
- the do-not-contact list. It has to stay, so nobody writes to this person again.
- in calls with somebody else, lines that hold only the first name of the person. You can delete the whole call under **Finished calls**.
- the brand, its website, your notes about it and its other facts. Look there for the name of the person too.
- the short lines about what the app did, and the log files. A message of Gmail in them can hold an email address.
- your own files in `knowledge`, also the notes that you saved or changed after a call
- what Perimystic already got about this brand, if you shared usage. The app then tells you that Perimystic has or may have a copy, and you have to ask Perimystic to delete it.

The button works only on this Mac. It does not delete emails in your Gmail, copies of your data that you made yourself, what Google keeps of a call, what an AI already got, or lines that were already shared with Perimystic. You have to see to those yourself.

Scout remembers that you deleted the person, and it does not take a name or an email address from this website again before you save a new person there yourself. If the person wants no more contact, also press **Never contact** on the page of the brand. Then Scout does not read that website any more. **Remove** next to a fact only hides the fact. It stays in the data file.
