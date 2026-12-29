# Security

## How the app protects you

- **Only your Mac can open it.** The app listens only on `127.0.0.1`. It refuses other computers and other host names.
- **Only the app window can open its pages.** The window knows a secret that is new at each start. Your browser and other programs get no page and can press no button. The secret lies in your data folder, so this does not stop a program that reads that folder.
- **Other websites cannot press its buttons.** Each button needs a secret mark from a page of the app.
- **Keys stay in the Keychain.** Keys and app passwords are not in a file, a log or a page.
- **Your yes is locked to the text.** The database refuses to change an email after your yes, and refuses to mark an email as sent without a yes. The same counts for a message for Instagram or LinkedIn. Its copy button is there only for the exact text with your yes.
- **All checks run again before each email.** This counts for your yes, the text, the address, your do-not-contact list and the fixed rules.
- **One sign of trouble stops all email.** One warning from Gmail or Google, or one email that comes back, is enough. Only you open it again.
- **If something is not clear, the app does not send.** If the do-not-contact list is lost, half written or cannot be read, no email leaves. The app does not make a new empty list in its place. If the connection breaks, the app looks into Sent and does not send the same email again by itself.
- **Scout visits only public websites.** It refuses addresses in your home network, follows `robots.txt` and reads at most twelve more pages next to the home page. From some shops it also reads the public list of products. A website that says "not now" is left alone until it may be asked again, and the app opens at most 600 pages a day.
- **AI answers are not trusted.** Code checks each AI text. An AI cannot give a yes and cannot send. Text from websites is marked as data, not as orders.
- **In a call you decide.** Price, discount, extra work, day, time, deal and promise are never answered. They stand on your list. The rules for this are fixed and can miss something, so read each suggestion. The helper next to a call lets you copy a suggestion only after your yes to its exact words.
- **The call assistant has one gate for its words.** Only three kinds pass: fixed lines of the app, your own saved answers word for word, and words that you typed or said yes to. An AI can pick a saved answer, but it writes no word that is said by itself. The program in the call holds no sentences. It says only what this gate lets through.
- **It says that it is an AI.** Its first words and its picture in the call say so. Nothing else is said before its first words are over, and no option takes them away.
- **It goes only where you send it.** It opens only a link of `meet.google.com`, only after your button, and it never comes in as a guest. When the app closes or breaks down, it leaves the call.
- **You can silence it at once.** Mute, stop, take over and leave need no AI.
- **The app never sees the Google password of the assistant.** You type it in Google Chrome, on the page of Google. The sign-in lies in a folder of its own that only your Mac account can open. The app does not read it.
- **The parts of the call assistant are checked.** Each download is compared with a fixed fingerprint, and no package may run a script of its own during the setup.
- **The microphone waits for you.** The helper next to a call listens only after you pressed **I told them** and **Start listening**.
- **Claude gets no tools from the app.** When Claude thinks for the app, it cannot open a file, run a command or go online for it.
- **The daily work only prepares.** It is off until you switch it on, and no command of an AI agent can switch it. It gives no yes and sends no email without one. The helper for a closed window has a switch of its own, and it runs with the rights of your Mac account, like the app.
- **An older copy never sends.** In each backup every yes is taken back and email is stopped. When you put one back, the app keeps what it can still read about emails that went out since then.
- **AI agents get a short list of commands.** Claude Code and Muse can use them only after you picked Claude or Muse in the app. No command says yes, sends, names a price, agrees a time, shows your price range or your do-not-contact list, touches a key, or starts, steers or reads the call assistant. None shows what was said in a call, unless you saved it in a note that is not private. Their emails pass the same checks as all others.
- **Nothing is shared before you accept the Terms and Conditions.** Accepting them switches sharing on, and you can switch it off at any time. No command of an AI agent can accept the terms or switch sharing. Your permission is looked up again before each delivery. The app can only add lines to the Google Sheet of Perimystic. It cannot read the Sheet, and it holds no Google password and no key. [PRIVACY.md](PRIVACY.md#sharing-usage-with-perimystic) lists what is shared.
- **You read what an agent wrote about you.** Until you did, no email gets a yes and none leaves.
- **The app window is built on your own Mac.** The installer builds it from the Swift files in the `macapp` folder. It is signed only on your Mac, not by Apple.
- **The installer checks its helper.** It compares the download with a fixed fingerprint. It never asks for your Mac password.

## What it cannot protect

- A person or program that uses your Mac account can open the app, read your data folder and may be able to ask the Keychain for the keys. Lock your Mac when you leave it.
- An AI agent in Terminal, like Claude Code, and the Muse app work with the rights of your Mac account. The commands of this app have no yes and no send. But if an agent does not follow its rules, or if a clever website fools it, it could read or change your data folder directly. Let it ask you before each action. The tightest way to use Claude stands in [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md#the-tightest-way).
- The same counts for the call assistant. A program with your rights could open its Google sign-in, or start the program in `joiner` by itself and give it words.
- **Google may block or limit the account of the call assistant.** A program steers its Chrome, and the app starts this Chrome without the usual sign for that. Read the rules of Google, and use an account that you can lose.
- The call assistant can understand something wrong, and it can pick a saved answer that does not fit. Listen to it, and keep **Mute it** near.
- The name of a person in a call is only what Google Meet shows. The assistant cannot check who it is.
- **We tested the call assistant only on a pretend Meet page,** and not in a real call.
- If you let an AI agent use your screen, it can click like you. Block this app for it.
- The app has no login of its own.
- The data folder is not locked with a password. Use FileVault.
- A clever website can still try to fool an AI. Read each fact and each email.
- An app password gives full access to that mailbox. A separate mailbox for this work is safer.
- When you share usage, Google and Perimystic have those lines. The app cannot take them back.
- The address of the Sheet of Perimystic is no secret. Whoever knows it can add false lines, but cannot read the Sheet with it.
- No outside expert has checked this app.

## Switch off all sending

To look around with no chance of sending, type these two lines in Terminal, in the app folder:

```
./sales-sq stop
BRAIN_NO_SEND=1 ./sales-sq start
```

The first line stops the app and the Sender. Closing the window is not enough here, because a Sender at work can go on. If the app still runs, the second line refuses to start and tells you to run `./sales-sq stop` first.

Now no email leaves, not even a test email. The call assistant goes into no real call. Usage is not shared with Perimystic either. This counts until you stop the app. Closing the window stops it too. The next normal start can send again.

## If you think a key was stolen

1. Open **More tools**, press **Sending** and then **Stop all email**.
2. Remove the app password at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Delete the AI key on the website of the service, and make a new one.

## Tell us about a problem

On the GitHub page, open **Security** and press **Report a vulnerability**, if this button is there. If it is not there, open an issue and ask for a private way to write. Do not write how to misuse the problem in public.

Never send us your data folder, a key, a password or names of real people. Show the problem with an invented brand at `example.com`.
