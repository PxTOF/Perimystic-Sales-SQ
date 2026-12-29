# Install Perimystic Sales SQ

You need:

- a Mac with macOS 13 or newer
- 1 GB of free space
- internet
- Apple's free Command Line Tools

You do not need to install Python. The installer gets its own copy and keeps it inside the app folder.

The [call assistant](#the-parts-of-the-call-assistant) needs a bit more. You can get that later.

### Get the Command Line Tools

The installer uses these tools to build the app window on your own Mac. If you are not sure that you have them, go on with the install. It checks this first and tells you if they are missing.

1. Open the app **Terminal**.
2. Type `xcode-select --install` and press Return.
3. Press **Install** in the window from Apple. Wait until it is done.
4. Double-click `Install.command` again.

## 1. Download

1. Open the GitHub page of Perimystic Sales SQ.
2. Press the green **Code** button. Then press **Download ZIP**.
3. Open your Downloads folder. If you see a ZIP file, double-click it. You now have a folder.
4. Move the folder to a place where it can stay, like your home folder. Do this before you install.

## 2. Install

1. Open the folder.
2. Double-click **Install.command**. A window with text opens. This is normal.
3. Wait. It counts from step 1 to step 5 and takes a few minutes. Step 5 builds **Perimystic Sales SQ.app** in the app folder.
4. When it says "Perimystic Sales SQ is installed", press Return. The app opens in its own Mac window, called Perimystic Sales SQ.

Now go on with [SETUP.md](SETUP.md).

### If macOS blocks the file

macOS may say that it cannot check `Install.command`, because it came from the internet. Allow it only when you downloaded the app from the page you trust.

1. Press **Done** or **Cancel** in the message. Do not press "Move to Trash".
2. Open the Apple menu, then **System Settings**, then **Privacy & Security**.
3. Scroll down to **Security**. You see a line about `Install.command`.
4. Press **Open Anyway**. Your Mac may ask for your password.
5. If it asks once more, press **Open**.

The same can happen one time with `Start.command`.

### If the install stops

The window tells you the reason in one sentence.

| What it says | What to do |
|---|---|
| No internet, or it blocks the download | Check your internet and double-click `Install.command` again. |
| Too little free space | Make 1 GB free and try again. |
| The Mac app cannot be built yet | The Command Line Tools are missing. Get them as shown in [Get the Command Line Tools](#get-the-command-line-tools). Then double-click `Install.command` again. |
| The Mac app could not be built | Open **System Settings**, then **General**, then **Software Update**. Update the Command Line Tools and try again. |
| Perimystic Sales SQ is open | Close the app window. If a Sender is still at work, type `./sales-sq stop` in Terminal, as shown [below](#stop-everything-at-once). Then try again. |
| A part of the app is missing | Download the whole folder again. |
| This folder cannot be written to | Move the folder to your home folder and try again. |

More details are in the file `install.log` in the app folder. You can run the installer again at any time. Close the app first. Your data stays.

## The parts of the call assistant

You need this only if you want to send the assistant into a Google Meet call. All other pages work without it.

You need:

- macOS 13.5 or newer
- [Google Chrome](https://www.google.com/chrome/) in your **Applications** folder. The app does not get it for you.
- 1 GB of free space. The parts take about 260 MB in the end.
- an English voice on your Mac. Most Macs have one.

1. Open **More tools** and press **Call assistant**.
2. Press **Get the parts**. The app downloads about 180 MB. This takes about two minutes with fast internet. The page shows each step.

The parts are free programs that hear, speak and join the call. They stay in the app folder. The app checks each download against a fixed fingerprint. [joiner/THIRD-PARTY.md](joiner/THIRD-PARTY.md) lists them.

You can do the same in Terminal, in the app folder: `./sales-sq meet-setup`. With `./sales-sq meet-setup --check` it only looks if all is there. If it stops, it tells you the reason in one sentence. More details are in the file `.tools/meet-setup.log` in the app folder. You can run it again at any time.

Then go on with [SETUP.md](SETUP.md#the-call-assistant). There you give the assistant its Google account.

We tried this only on one Mac with an Apple chip and macOS 26, and not on an Intel Mac.

## Start and stop

- **Start:** double-click **Perimystic Sales SQ.app** in the app folder. Or double-click **Start.command**. It builds the app first if it is missing, and you can close its text window after that. Start the app again after you restart your Mac.
- **Stop:** close the app window or press Cmd+Q. This also stops the small server that the app started. If the assistant is in a call, it leaves the call.

The pages open only in this window. A browser shows only a short message. If you see that message inside the window, stop everything as shown below and open the app again. If it comes one more time, double-click `Install.command`. That builds the window again, and your data stays.

If the Sender is still at work, the app asks you first. If you quit anyway, the Sender goes on with the emails you said yes to. To stop the sending, open **More tools**, press **Sending** and then **Stop all email**.

Keep **Perimystic Sales SQ.app** inside the app folder. You can drag it to the Dock to start it from there. If you move only the app somewhere else, it still looks for the folder where it was built. If that folder is gone, the app shows a message in its window.

### Stop everything at once

Open the app **Terminal**. Type `cd `, with a space at the end. Drag the app folder into the window and press Return. Then type this and press Return:

```
./sales-sq stop
```

This closes the window and stops the app and the Sender at once. Emails that were not sent keep waiting. `./sales-sq status` shows what is running.

If another program uses the same port, start with another number: `BRAIN_PORT=8800 ./sales-sq start`. Type this in Terminal, in the app folder.

## Where your data is

Your data is not in the app folder. It is in the folder **Perimystic-Sales-SQ-Data** in your home folder. In Finder, press **Go**, then **Home**.

## Update

1. Make a backup (see below).
2. Stop everything with `./sales-sq stop`, so the Sender stops too.
3. Download the new version and put its folder next to the old one.
4. Double-click `Install.command` in the new folder. It uses the same data folder, so your answers and brands are still there.
5. If the old app is in your Dock, drag it out and drag the new one in.
6. If you use the Claude app or Muse, open **Settings** in the new app, press **Connect your brain** and copy the texts again. They hold the place of the app folder. In the Claude app put the new part `sales-sq` into its file. In Muse add the new folder under **Allowed folders**.
7. If you use the call assistant, open **More tools**, press **Call assistant** and then **Get the parts**. They are kept in the app folder, so the new one needs its own. Its Google account stays signed in, because this is in your data folder.
8. When all works, put the old app folder in the Trash.

If you update from a version without the Terms and Conditions, the app shows them first. Nothing works and nothing is shared until you accept them. Accepting them switches the sharing of usage on. If you said no to sharing before, or switched it off, it stays off. You find the switch in **Settings**.

If you move the whole app folder to another place, run `Install.command` there one more time, and do point 6 again. Then open the app once, so the helper of the daily work finds the new place.

## When something does not work

Open **Settings** and press **See if everything is all right**. If the app does not open, type `./sales-sq doctor` in the app folder. Both show one line for each part and what you can do. They change nothing. No line holds an address, a name or a key.

## Backup

The app makes one backup each day while it is open, and also when the helper of the daily work runs. It checks the copy and keeps the newest 7 in the folder `backups` in your data folder. In **Settings**, under **Backup**, you see the last one, and you can press **Back up now**.

When a new version of the app opens your data for the first time, it also keeps a copy of the database from before, with a name like `before-update`. Data from before an update or before you put a backup back goes after 30 days.

These backups are on the same Mac. If the Mac breaks or gets lost, they are gone too. So copy one of the zip files to an outside disk from time to time. They hold names, email addresses, your notes and the lines of your calls, so keep them private.

To go back to one of them:

1. Stop everything with `./sales-sq stop`.
2. Type `./sales-sq restore `, with a space behind it. Drag the zip file into the Terminal window and press Return. The app checks the file first. Your data from before moves into its own folder in `backups`. Everybody who is on your do-not-contact list now stays on it.
3. Open the app. Email is stopped and every yes is taken back. If the app can still read your database from before, it takes over which emails went out since then, who wrote back and which companies are stopped. The switches for the daily work and its helper stay as they were just before. The words of newer replies are not in the backup. Add the replies that came since then, look into Sent in Gmail, and only then press **Open email again**.

You can also copy the whole data folder yourself:

1. Stop everything with `./sales-sq stop`, so the Sender stops too.
2. Copy the folder `Perimystic-Sales-SQ-Data` to a safe place, like an outside disk.

The copy holds names, email addresses, your notes and the lines of your calls, so keep it private. It also holds the Google sign-in of the call assistant, in the folder `meet-profile`. On a new Mac, sign the assistant in again. It also holds your choice about sharing usage. It does not hold your AI keys or app passwords. On a new Mac you paste them again.

To go back to a backup, stop everything the same way and put the copied folder back in your home folder with the same name.

## Uninstall

If you share usage, open **Settings**, then **Share usage**, and press **Switch sharing off** first. This deletes the lines that still wait. What Perimystic already has stays there until you ask Perimystic to delete it, see [PRIVACY.md](PRIVACY.md#switch-it-off).

1. If you saved AI keys, open **Settings**, press **Connect your brain** and press **Remove key** for each one. Delete the keys on the websites of the AI services too. If you used Claude or Muse, the last part of [CONNECT-CLAUDE.md](CONNECT-CLAUDE.md) and [CONNECT-MUSE.md](CONNECT-MUSE.md) says how to stop that.
2. If you used the call assistant, open **More tools**, press **Call assistant**, open **Its parts and its Google account** and press **Sign it out**. If you do not need its Google account any more, delete that at Google.
3. If you added Gmail, open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) and remove the app password there.
4. If you switched on the helper, open **Settings**, then **Work every day by itself**, and take away the tick **Also work while this window is closed**. Then stop everything with `./sales-sq stop`, so the Sender stops too.
5. Open the Mac app **Keychain Access** and search for `perimystic-sales-sq`. Delete what you find.
6. Put the app folder in the Trash. The parts of the call assistant are in there too. If the app is in your Dock, drag it out.
7. Put the folder `Perimystic-Sales-SQ-Data` in the Trash too, if you do not need your data any more. **This removes all your brands, emails and your do-not-contact list.** Keep a copy of `exclusions.csv` if you may write to brands again.
