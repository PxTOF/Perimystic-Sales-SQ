# Connect Muse

Muse is the AI agent of Meta. Its Mac app can work with folders and programs on your Mac when you allow it. So you can talk with Muse, and Muse works with Perimystic Sales SQ for you: it asks you the questions, adds brands, reads websites and writes emails.

**No email leaves without your yes.** You press it alone, in the window of Perimystic Sales SQ.

**We did not test this with a real Muse account.** We tested the commands that Muse uses. The names of the settings below are from the Muse app for Mac of December 2026. Meta can change them.

## What is different from Claude and from free AI keys

Muse works only from its own side. Perimystic Sales SQ cannot call Muse. So a button in the app, like **Write a first email**, does not use Muse. It uses your free AI keys if you left that tick on, or simple text. The call assistant does not use Muse either.

If you want Muse to write an email, ask Muse for it.

## What you need

- Perimystic Sales SQ, installed with [INSTALL.md](INSTALL.md)
- a Mac with macOS 15 or newer
- the Muse app for Mac from Meta, and an account there. Meta first offered Muse in the United States, so it may not work in your country yet.

Muse has a free plan with a limit, and paid plans. Meta decides about both.

## Connect it

1. Get the Mac app from Meta at [muse.ai](https://muse.ai) and sign in there. Never type this password into Perimystic Sales SQ.
2. In Perimystic Sales SQ, open **Settings**, press **Connect your brain** and then **Use Muse**. The app asks you once, because the things that Muse reads here go to Meta. Without this step, every command says no.
3. Press **Test the commands**. It should say that the commands work.
4. In Muse, open **Muse Settings**, then **File system access**. Under **Allowed folders** add the folder of the app. This is the folder with `AGENTS.md` in it.
5. Do not add the folder `Perimystic-Sales-SQ-Data`. Your private data is in there. Leave it out of **Blocked folders** too, because this could stop the commands.
6. Look at the line **Run commands** in Muse. Choose that Muse asks you before each action.
7. If **Computer use** is on in Muse, open **Blocked apps** and add Perimystic Sales SQ. Then Muse cannot click in its window, and only you can press yes.
8. In Perimystic Sales SQ, press **Copy the text for Muse**. Paste it into a chat in Muse.

Muse then reads the file `AGENTS.md`. It holds all rules and all commands. Muse tells you what is done and what is missing, and asks you one question at a time.

When Muse wants to run something, it may show you a card. Look at the command. The commands of this app begin with `./sales-sq agent`. You can allow these. Say no to other commands if you did not ask for them.

## What Muse may do, and what only you do

Muse may:

- ask you the questions and save your answers
- add brands and read their websites
- tell you if a brand looks like a client you want
- write emails and check them
- write short messages for Instagram and LinkedIn
- draft an answer when somebody writes back
- put somebody on your do-not-contact list, and stop all email
- put new lines on your rules and on the other lists that stop an email, but never take one off

Only you:

- say yes to an email or a message, or change it
- press **Start sending**, or **Yes, send** on Home. Then the Sender sends the emails with your yes by itself
- copy and send a message or an answer
- decide if a brand is a good fit
- name a price, and agree to a day, a time or a deal
- fill in your price range and your times for calls
- connect Gmail and AI keys
- send the call assistant into a call, steer it, or sign it in to Google
- switch the sharing of usage with Perimystic on or off

There is no command for the things that only you do. If you gave Muse your Gmail or your calendar for other work, tell it not to use them for this. The start text says so too.

When Muse saved answers for you, open **Ask Brain**, read them at the top and press **I read them, they are right**. Before that no email gets a yes, and the call assistant goes into no call.

## What goes to Meta

Muse thinks on the computers of Meta. All that you tell Muse and all that the commands show goes there: your answers, brands, facts, the size and the followers of brands, emails, messages, replies and the notes that are not private.

The commands never show what was said in a call, unless you saved it in a note that is not private. They also never show your price range, your days and times for calls, your do-not-contact list, private notes, notes that name somebody from this list, keys or passwords. They hide email addresses and phone numbers in facts, emails, replies and notes by their shape. Your own answers are shown as you wrote them, so an email address or a phone number in your last lines goes along. Muse can still see these things if you give it your data folder or a picture of the app window, so do not do that.

Meta may use your chats to train its models. In Muse you can switch this off under **Data controls**.

## What this cannot protect

Muse runs commands with the rights of your Mac account. The commands of this app have no yes and no send, and the text files tell Muse to stay out of your data. But a program with your rights can find a way around such rules. So let Muse ask you before each action, and read what it wants to do.

## If it does not work

| What you see | What to do |
|---|---|
| The owner has not let an AI agent work here yet, or the owner picked Claude | Press **Use Muse** in Perimystic Sales SQ. |
| Muse cannot find the folder or read `AGENTS.md` | Add the app folder under **Allowed folders** in Muse. |
| Muse says that it cannot run commands on this Mac | Look at **Run commands** in Muse. It must not stand on never. Talk to Muse in the Mac app, not on the phone or on the web. |
| The app is not installed in this folder yet | Double-click `Install.command` first. |
| Muse is not offered in your country | Use free AI keys, or Claude. See [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md). |
| Muse wants to click in the app window | Say no. Add Perimystic Sales SQ to **Blocked apps** in Muse. |

If Muse cannot do it at all, copy what **Test the commands** says and look at the row for it.

## Stop using Muse

Press **Use free AI keys** on the page **Connect your brain**. From then on every command says no to every AI agent.

In Muse, take the app folder out of **Allowed folders** too. This is most important when you pick Claude next, because Muse does not always say its name, and then the app cannot tell who uses a command.
