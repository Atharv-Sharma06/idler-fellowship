# Owner's page: the paid pilot, step by step

**For the project owner only.** You do not need to read any code. Three things happen on your side: some clicks
on the provider's website (the *Console*), a few lines you type in a terminal window you open yourself, and short
answers in the chat. The assistant does everything else. The full technical plan, for the assistant, is
`docs/PILOT_RUNBOOK.md`; this page is the part that is yours.

**Time:** about one hour of your attention, spread over two days, plus the separate 100-minute review in
`docs/HUMAN_REVIEW_CHECKLIST.md` that must be signed first. The test run needs one day of waiting, because the
provider's bill is only final some hours after the requests.

**The one rule:** the API key (a long secret text starting with `sk-ant-`) is pasted in exactly two places: the
Console page that shows it to you, and the private card or private file of step 3. **Never** in the chat, in a
note, an e-mail or a screenshot, in a file inside the repository, or in a command. If it ever lands anywhere else,
delete the key in the Console at once (see "Emergency stop") and make a new one: that costs two minutes.

## What you are approving

When you answer "yes" to the budget question you authorize:

* spending **at most 17 US dollars in total**, the small test run and the pilot together, out of your research
  credits;
* for **one experiment only**, the preregistered design whose fingerprint the assistant shows you;
* through **one dedicated key and one dedicated workspace**, and only through the gateway program on this computer.

You do **not** authorize: the other 183 dollars, a second experiment, a higher limit "just to finish", or a second
key. Anything beyond the 17 dollars needs a new decision from you. You can stop the pilot at any moment.

## Words used on this page

| Word | Meaning |
| --- | --- |
| **Console** | the provider's website where you manage the account, keys, limits and bills |
| **workspace** | a separate box inside your account with its own keys and its own spending limit |
| **API key** | the secret that lets a program spend your money; treat it like a card number |
| **spend limit** | a monthly cap the *provider* enforces: when it is reached, the provider refuses every further request |
| **auto-reload** | an option that buys more credit by itself when the balance is low: it must be **off** |
| **ledger** | the accounting book on this computer (a file) that records every cent granted, reserved and spent |
| **gateway** | a small program on this computer that every paid request must pass through. It holds the key, and it refuses to send a request that could push the spending over the limit |
| **canary** | a very small first test (at most 2 dollars) to see that the provider's real answers look the way the program expects |
| **preregistration** | the written plan of the experiment and of how its results will be judged, frozen before any paid result is seen |

## Step 1: a separate workspace with a hard limit (10 minutes, Console)

1. Sign in to the Console. Create a new workspace, for example named `cascadebench-pilot`, and put nothing else in
   it. (Menu names may differ a little: if you cannot find something, tell the assistant what you see.)
2. Open the **Spend limits** page. For this workspace set a monthly limit of **17 USD**. Save, reload the page, and
   check that it still says 17.
3. Open the **Billing** page. Check that **auto-reload is off**. Write down the credit balance (the number only).
   Do not top up for this pilot.
4. If the Console offers a default *inference region* for the workspace, leave it on **global**.
5. Open the **Rate limits** page and tell the assistant the tier it shows (for example "Evaluation" or "Start").
   It decides how many trials run at once.

The limit resets on the 1st of the month. The pilot must therefore finish before the end of the month; the assistant
will not start it in the last two days.

## Step 2: one key (3 minutes, Console)

Create **one** API key *inside that workspace*, named for example `pilot-1`. The Console shows the key once.
Keep that page open for step 3. Use this key for nothing else, ever.

## Step 3: hand the key over without typing it in the chat (5 minutes)

**Option A, the private card.** The assistant will open a small card in the chat window with one text box. Paste the
key into that box and press the button. The key does not appear in the chat: the assistant receives only a temporary
file name and copies that file to a private place on this computer without displaying it. Afterwards it tells you the
file's permissions (they must read `600`), nothing more. (This card has not been tried yet with a real key; if
anything looks different from this description, stop and use Option B.)

**Option B, you do it yourself** (the assistant never touches the key). Open your WSL terminal (the Ubuntu window)
and type:

```bash
mkdir -p ~/.config/cascadebench && chmod 700 ~/.config/cascadebench
install -m 600 /dev/null ~/.config/cascadebench/pilot-anthropic.key
nano ~/.config/cascadebench/pilot-anthropic.key
```

Paste the key, press `Ctrl+O`, `Enter`, `Ctrl+X`. In both options: afterwards clear the Windows clipboard history
(`Windows key + V`, "Clear all") so the key does not stay on the clipboard.

Then write a short record file the assistant asks for (`ledger/console-record.txt`: the date, "workspace limit 17",
"auto-reload off", "region global", "key used by this pilot only", your initials). It contains no secret.

## Step 4: what you will type in a terminal (10 minutes)

These commands ask *you* to type a confirmation. That typing is the moment you authorize. Know what this
safeguard is and what it is not. The commands refuse to run unless a terminal is attached and the exact word is
typed, which stops a script or the assistant from authorizing something **by accident**. It does **not** prove who is
typing: any program that runs as the same operating-system user as you can open a pseudo-terminal, or pass the flag
`--yes-i-am-the-user` (it exists for owners who script the command), and type the word, which is printed in the
prompt. The assistant is instructed never to do this and nothing in the program can enforce that instruction. What
limits your money whatever anyone types lies outside the program: the 17 dollar limit you set on the workspace in the
Console (step 1), auto-reload being off, and your ability to delete the key. That is why step 1 matters more than
this step. Open the Ubuntu window and run
`cd ~/projects/CascadeBench && source scripts/env.sh`. Then the assistant gives you the exact lines; they look like
this (use your own words after `--instruction`; **the text goes into the ledger and may become public** if the
ledger is published, so write nothing you would not put on a website):

```bash
cb budget grant --ledger ledger/ledger.jsonl --amount 17 --source "research credits, pilot allocation" \
  --ref pilot-credit-2026-12 --instruction "<your words: I set aside exactly 17 US dollars for the pilot>"
cb budget authorize --ledger ledger/ledger.jsonl --experiment pilot-1-canary --limit 2 --approved-by "<your name or initials>" \
  --instruction "<your words: the canary may spend at most 2 dollars, part of the 17>"
```

Each command prints what it is about to write and waits. Read it, then type the word it asks for (`pilot-credit-2026-12`,
then `pilot-1-canary`) and press Enter. A typo means nothing is written.

**After the canary succeeded** (next day) you type one more, the actual pilot permission:

```bash
cb budget authorize --ledger ledger/ledger.jsonl --experiment pilot-1 --limit 17 --approved-by "<your name or initials>" \
  --instruction "<your words: the preregistered pilot may spend at most 17 dollars in total, canary included>"
```

and, to start the run, one command that prints the plan and the cost and asks you to type `pilot-1`:

```bash
cb run configs/experiments/pilot-1.toml --ledger ledger/ledger.jsonl --concurrency 4 --max-batches 1
```

(the assistant will give you the exact `--concurrency`, 4 in the plan of 2026-12-15, and the same line with
`cb resume jobs/pilot-1` for the later batches). Run it inside `tmux new -s pilot` so that closing the window does not
stop it. The pilot runs one paid model, Claude Haiku 5.5, on 36 tasks with 3 attempts each (108 paid trials); the
dearer model of the first plan was dropped before the freeze (`docs/PREREGISTRATION.md` 2.4), so this command and its
`cb resume` lines are the whole pilot.

## Step 5: the canary day (10 minutes, then a day later 5 minutes)

The assistant sends a handful of tiny requests and then runs **one short test trial** (together a few cents to about
forty cents). For the trial you type one more command and its confirmation, exactly like the others:

```bash
cb run configs/experiments/pilot-1-canary.toml --ledger ledger/ledger.jsonl --concurrency 1
```

**The next day**, read these numbers on the Console
for the workspace and tell the assistant: the **Cost** page total in dollars, and on the **Usage** page the input and
output token counts per model. They are compared with the assistant's own records; the difference must be under
2 cents. **How to check that the limit works:** the **Spend limits** page shows the workspace's usage against the
17 dollar limit, and that bar should have moved by those few cents. (There is no safe way to test the limit by
spending 17 dollars; the limit is the provider's documented behaviour, backed by the gateway's own ceiling and by
the credit balance with auto-reload off.)

## What you will be asked in the chat

"Is the key handed over?" (yes/no) - "What does the Spend limits page say for the workspace?" (a number) - "What
tier does Rate limits show?" - "What is the Billing balance?" (a number, before and after) - "Please type these two
commands in your terminal" - "What do Cost and Usage say for the workspace?" (numbers) - and the one real decision:
"Do you approve the pilot budget of at most 17 dollars?" You may always answer "stop".

## What you must never do

* Paste the key into the chat, a file in the repository, an e-mail, a ticket or a screenshot.
* Use the key, or the workspace (the Console playground included), for anything else. Its bill must be the pilot's.
* Turn auto-reload on, raise the workspace limit, or top up during the pilot to "let it finish".
* Let anyone (or anything) type the confirmations for you, or pass the option `--yes-i-am-the-user`.
* Reuse the key after the pilot.

## Emergency stop

**The one action that stops all paid spending at once:** in the Console, open the workspace's API keys and
**delete (or disable) the pilot key**. From that second the provider rejects every request; the gateway notices,
halts itself and nothing more can be spent. Do this first if you suspect the key leaked or something looks wrong,
and then tell the assistant "STOP".

A gentler stop, from your terminal: `cb stop jobs/pilot-1` (the run ends cleanly after the batch's trials are
cancelled; it can be resumed later).

## After the pilot (10 minutes)

The assistant waits 4 to 24 hours; you read the Cost and Usage numbers again and the Billing balance. If they match
the assistant's records the pilot can be reported, otherwise it is not. Then **delete the key** in the Console and tell
the assistant: it checks that no copy is left on this computer (it searches without displaying the key) and deletes the
key file. You decide whether the ledger file (it holds your approval texts) is published or kept private.
