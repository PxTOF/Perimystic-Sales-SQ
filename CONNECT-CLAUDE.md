# Connect Claude

Claude is the AI of Anthropic. It can do the brain work of Perimystic Sales SQ. There are two ways, and you can use both.

| Way | What happens | Where you work |
|---|---|---|
| **1. Claude thinks for the app** | You press a button, like **Write a first email**. The app asks your Claude and checks the answer. In the daily work the app asks it only when you ticked that in **Settings**. | In the app window |
| **2. Claude works with the app** | You talk with Claude. It asks you the questions, adds brands, reads websites and writes emails with the commands of the app. | In Terminal or in the Claude app |

In both ways **no email leaves without your yes.** You press it alone, in the app window.

## What you need

- a Mac with macOS 13 or newer
- Perimystic Sales SQ, installed with [INSTALL.md](INSTALL.md)
- Claude Code, the free program of Anthropic for Terminal
- a paid Claude plan (Pro, Max, Ultra, Team or Enterprise) or a Claude Console account. The free Claude plan does not include Claude Code.

## Get Claude Code

The page **Connect your brain** in the app shows which of these steps are still open.

1. Open the app **Terminal**.
2. Paste this line and press Return. It gets Claude Code from Anthropic:

   ```
   curl -fsSL https://claude.ai/install.sh | bash
   ```

3. Close the Terminal window and open a new one.
4. Paste this line and press Return:

   ```
   ~/.local/bin/claude auth login
   ```

5. Your browser opens a page of Anthropic. Sign in there.

Perimystic Sales SQ never asks for your Claude password and never sees your sign-in. If something asks you for it inside the app window, do not type it.

## Way 1: Claude thinks for the app

1. Open **Settings**, press **Connect your brain** and then **Use Claude**. The app asks you once, because your answers, facts about brands, their size and followers, emails, messages, replies, single lines of a live call and the notes that are not private then go to Anthropic.
2. Press **Test Claude**. Claude gets one tiny question for each model that you picked.
3. Work with the app as always.

You can pick a model for each kind of work. Sonnet is a good start for smart work and Haiku for simple work. Opus uses up your plan the fastest.

You can also tick that your free AI keys help when Claude cannot answer. This is off at the start.

For each piece of work the app starts your own Claude Code in an empty folder. It has no tools there: it cannot open a file, run a command or go online for the app. It gets only the words for this work and gives words back. The app checks them with the same rules as the words of every other AI.

## Way 2: Claude works with the app

First press **Use Claude** in the app. Without this, every command says no.

### In Terminal

1. Open **Terminal**. Type `cd `, with a space at the end. Drag the app folder into the window and press Return.
2. Type `claude` and press Return. If Terminal says `command not found`, type `~/.local/bin/claude`.
3. Claude Code asks if you trust this folder, and if it may use the server `sales-sq`. Say yes if you got the app from the page you trust.
4. In the app, open **Settings**, press **Connect your brain** and then **Copy the text for Claude**. Paste it into Terminal and press Return.
5. Claude tells you what is done and what is missing. Answer its questions, one at a time.

Claude Code asks you before it uses a command for the first time. The commands of this app begin with `./sales-sq agent`, or the tools have the name `sales-sq`. For these you can say that it need not ask again. For other commands, read first what Claude wants to do.

### In the Claude app

1. Open the Claude app. Open its **Settings**, then **Developer**, then **Edit Config**. You see a file called `claude_desktop_config.json`. Open it with TextEdit.
2. In Perimystic Sales SQ, open **Settings**, press **Connect your brain** and then **Copy the text for the Claude app**. Paste it into the file. If the file already holds something, do not delete that. Add only the part `sales-sq` under `mcpServers`.
3. Save the file. Quit the Claude app and open it again.
4. In Perimystic Sales SQ press **Copy the text for Claude** and paste it into a new chat. Claude cannot open files there. It gets the rules from the server `sales-sq`.

We did not test this with the Claude app. We tested the same commands with Claude Code.

### The tightest way

Do you want Claude to have nothing but the commands of this app? Then start it like this, in the app folder:

```
CLAUDE_CODE_DISABLE_ARTIFACT=1 claude --tools "" --strict-mcp-config --mcp-config .mcp.json
```

Now Claude cannot open files, cannot use Terminal and cannot put a page on the internet. It has only the commands, and none of them can say yes or send.

## What Claude may do, and what only you do

Claude may:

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

When Claude saved answers for you, open **Ask Brain**, read them at the top and press **I read them, they are right**. Before that no email gets a yes, and the call assistant goes into no call.

## Limits and cost

- Each piece of work counts against the limits of your Claude plan, the same as your own work in Claude Code. The app cannot see how much is left.
- When your plan is full, Claude stops until the limit opens again. The app then uses your free AI keys if you ticked that, or simple text.
- With a Console account each use costs money.
- The app asks one Claude at a time. A piece of work can take from a few seconds to more than a minute.
- Claude can be wrong. Read each email yourself.

## What goes to Anthropic

The words for each piece of work go to Anthropic. [PRIVACY.md](PRIVACY.md) has the list. When you talk with Claude yourself, all that you type and all that the commands show goes there too.

When Claude thinks for the app, single lines of a live call go there too, but only after you pressed **I told them** in this call. When the call assistant is in the call, this begins only after it said its first words to the end. There Claude only picks which of your saved answers fits, or it writes a suggestion that waits for your yes. Claude hears no sound. [PRIVACY.md](PRIVACY.md#what-an-ai-sees-of-a-call) says which lines. The first suggestions come from this Mac, without AI. No command shows what was said in a call, unless you saved it in a note that is not private.

Your price range, your days and times for calls, your do-not-contact list, private notes, notes that name somebody from this list, keys and passwords do not go there. Email addresses and phone numbers in facts, emails, replies and notes are hidden by their shape. Your own answers are shown as you wrote them, so an email address or a phone number in your last lines goes along.

With a Pro, Max or Ultra plan you decide yourself if Anthropic may train its models with your chats: [claude.ai/settings/data-privacy-controls](https://claude.ai/settings/data-privacy-controls). Anthropic says that it does not do this by default for Team and Enterprise.

## What this cannot protect

In Terminal, Claude Code works with the rights of your Mac account. The commands of this app have no yes and no send. The files in this folder also tell Claude to stay out of your data folder and out of your keys, and Claude Code blocks its own file tools there. But a program with your rights can find a way around such rules. If you want to be sure, use the tightest way above.

## The rules of Anthropic

Please read this before you use way 1 for more than a try.

Anthropic lets you use your own plan in your own Claude Code. It does not let other companies offer a Claude sign-in in their apps, or send requests through your plan for you. This app has no Claude sign-in. It starts the normal Claude Code that you installed and signed in to yourself, on your own Mac.

We read the rules in December 2026. They do not say clearly if this is fine for way 1. Way 2, where you work in Claude Code yourself, is the way that Claude Code is made for. If you want to be sure about way 1, ask Anthropic, or use way 2 or free AI keys. The rules are here: [code.claude.com/docs/en/legal-and-compliance](https://code.claude.com/docs/en/legal-and-compliance).

## If it does not work

| What you see | What to do |
|---|---|
| Claude Code is not on this Mac | Do the steps under [Get Claude Code](#get-claude-code). Then open **Connect your brain** again. |
| Terminal says `command not found: claude` | Claude Code is there, but Terminal does not find it by its name. Use the lines on the page **Connect your brain**, or type `~/.local/bin/claude` for `claude`. |
| Claude Code is not signed in | Copy the line from the page **Connect your brain** into Terminal. |
| The limit of your Claude plan is reached | Wait until it opens again, or tick that your free AI keys may help. |
| Your Claude account has no credit left | You use an account that pays for each use. Add credit there, or sign in with your plan. |
| This Claude model is not in your plan | Pick another model on the page **Connect your brain**. |
| This Claude Code is too old | Type `claude update` in Terminal, or `~/.local/bin/claude update`. |
| Claude is busy now, or too slow | Try again in a few minutes. |
| The owner has not let an AI agent work here yet, or the owner picked Muse | Press **Use Claude** in the app. |
| The app is not installed in this folder yet | Double-click `Install.command` first. |

## Stop using Claude

Pick another way on the page **Connect your brain**. From then on the app does not ask Claude, and the commands say no to it. In the Claude app, also take the part `sales-sq` out of its file. To sign out of Claude Code, type `claude auth logout`.
