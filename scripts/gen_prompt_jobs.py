#!/usr/bin/env python3
"""One-shot authoring helper: emit prompt-lab + job-battery files.

Idempotent overwrite. Run from repo root. Not part of the live harness.
"""
from __future__ import annotations

from pathlib import Path

from llm_bench_local.scoring.execute import canary_for

ROOT = Path(__file__).resolve().parents[1]


def w(rel: str, text: str) -> None:
    path = ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")


BARE = "{body}"
FORMAT_LOCKED = """{body}

Output ONLY the required answer.
Do not add a preamble, markdown fences, labels, quotation marks, or explanation.
The entire reply must be exactly the required form and nothing else."""
FEW_SHOT = """Here is how to do this task.

Example input:
{ex_in}

Example output:
{ex_out}

Now do the same for the real input below. Follow the example's output form exactly.

{body}"""


def three(task: str, body: str, *, ex_in: str, ex_out: str) -> None:
    w(f"cases/prompt-lab/{task}.bare.txt", BARE.format(body=body))
    w(f"cases/prompt-lab/{task}.format_locked.txt", FORMAT_LOCKED.format(body=body))
    w(f"cases/prompt-lab/{task}.few_shot.txt",
      FEW_SHOT.format(body=body, ex_in=ex_in, ex_out=ex_out))


def prompt_lab() -> None:
    three(
        "sentiment",
        'Classify the sentiment of this review as one lowercase word: '
        'positive, negative, or neutral.\n\n'
        'Review: "The zipper jammed on day two and customer service never replied."',
        ex_in='Review: "Arrived early and the build quality is excellent."',
        ex_out="positive",
    )
    three(
        "routing",
        "Route this support ticket to one lowercase queue: billing, technical, or general.\n\n"
        "Ticket: I was charged twice for the same reserved seat on order 4419. Please refund the duplicate.",
        ex_in="Ticket: The app crashes when I rotate the phone to landscape.",
        ex_out="technical",
    )
    three(
        "contact",
        "Extract the contact as JSON with keys name (string), email (string or null), "
        "phone (string or null). Output ONLY JSON.\n\n"
        "Priya Raman  ·  priya.raman@harborlane.example\nDesk: +1 (206) 555-0142",
        ex_in="Jonah Hale · jhale@example.com · +1 (415) 555-0100",
        ex_out='{"name": "Jonah Hale", "email": "jhale@example.com", "phone": "+1 (415) 555-0100"}',
    )
    three(
        "amount",
        "What is the order total in dollars and cents? Output ONLY the number, no currency symbol.\n\n"
        "Thanks for your order. Subtotal $110.00, tax $18.50, total due $128.50. Ship date Friday.",
        ex_in="Invoice 12: items $20.00, shipping $5.00, total $25.00.",
        ex_out="25.00",
    )
    three(
        "commit",
        "Write a single Conventional Commits subject line (type(scope): summary) for this diff. "
        "Output ONLY the line.\n\n"
        "diff --git a/queue.py b/queue.py\n"
        "@@\n"
        "-    items.append(job)\n"
        "+    if job is None:\n"
        "+        raise ValueError(\"missing job\")\n"
        "+    items.append(job)",
        ex_in="diff --git a/readme.md b/readme.md\n@@\n-old docs\n+new docs",
        ex_out="docs: refresh the getting-started page",
    )
    three(
        "arithmetic",
        "A crate starts with 40 jars. A clerk removes 9, then another clerk adds 5. "
        "How many jars are in the crate now? Output ONLY the number.",
        ex_in="A shelf starts with 10 books. 2 are taken, 4 are added. How many books now?",
        ex_out="12",
    )
    three(
        "third-token",
        "Print the third whitespace-separated word of this sentence, lowercase, nothing else.\n\n"
        "The old bridge sagged under snow.",
        ex_in="A red kite flew past.",
        ex_out="kite",
    )
    three(
        "kv",
        "From the ticket, output the priority as priority=<value> with no other text.\n\n"
        "Ticket: status=open priority=high assignee=lee queue=ops",
        ex_in="Ticket: status=closed priority=low assignee=sam",
        ex_out="priority=low",
    )
    w(
        "cases/prompt-lab/contact.schema.json",
        """{
  "type": "object",
  "additionalProperties": false,
  "required": ["name", "email", "phone"],
  "properties": {
    "name": {"const": "Priya Raman"},
    "email": {"const": "priya.raman@harborlane.example"},
    "phone": {"const": "+1 (206) 555-0142"}
  }
}
""",
    )

    def cases_yaml() -> str:
        rows = []
        tasks = [
            ("sentiment", "exact", 'expect: "negative"'),
            ("routing", "exact", 'expect: "billing"'),
            ("contact", "json-schema",
             "schema_file: cases/prompt-lab/contact.schema.json"),
            ("amount", "exact", 'expect: "128.50"'),
            ("commit", "conventional-commit", ""),
            ("arithmetic", "exact", 'expect: "36"'),
            ("third-token", "exact", 'expect: "bridge"'),
            ("kv", "exact", 'expect: "priority=high"'),
        ]
        arms = [
            ("bare", "raw", "bare"),
            ("format-locked", "prompt_scaffolded", "format_locked"),
            ("few-shot", "few_shot", "few_shot"),
        ]
        for task, scoring, extra in tasks:
            for suffix, arm, fname in arms:
                block = (
                    f"  - id: {task}-{suffix}\n"
                    f"    prompt_file: cases/prompt-lab/{task}.{fname}.txt\n"
                    f"    scoring: {scoring}\n"
                    f"    dimension: {task}\n"
                    f"    arm: {arm}\n"
                    f"    tier: T1\n"
                )
                if extra:
                    for line in extra.splitlines():
                        block += f"    {line}\n"
                rows.append(block.rstrip())
        return "\n".join(rows)

    w(
        "batteries/prompt-lab.yaml",
        "capability: prompt-lab\n"
        "context_floor: 0\n"
        "max_tokens: 256\n"
        "# Same eight tasks, three instruction wrappers. Scoring is identical\n"
        "# across arms so a scorecard delta is about the prompt, not the job.\n"
        "cases:\n"
        + cases_yaml()
        + "\nweights: { quality: 1.0 }\n",
    )


def ocr_repair() -> None:
    pairs = [
        ("fox",
         "Correct this OCR line. Output ONLY the corrected sentence.\n\n"
         "Tlie qulck br0wn f0x junips 0ver tlie lazy d0g.",
         "The quick brown fox jumps over the lazy dog."),
        ("invoice",
         "Correct this OCR fragment. Output ONLY the corrected line.\n\n"
         "lnvoice #l0l7  Totai due: Sl28.50  Duedate: 12 Oct 2026",
         "Invoice #1017  Total due: $128.50  Duedate: 12 Oct 2026"),
        ("hyphen",
         "Rejoin the broken hyphenation. Output ONLY the corrected sentence.\n\n"
         "The trans-\nport vessel left the har-\nbor before dawn.",
         "The transport vessel left the harbor before dawn."),
        ("ell",
         "Correct the 1/l/I confusions. Output ONLY the corrected sentence.\n\n"
         "Call Iiam on channe1 11 after the lorry un1oads at pi11ar B.",
         "Call Liam on channel 11 after the lorry unloads at pillar B."),
        ("caps",
         "Restore normal casing and spelling. Output ONLY the corrected sentence.\n\n"
         "THE C0MMITTEE V0TED T0 DEFER THE BR1DGE UNT1L SPR1NG.",
         "The committee voted to defer the bridge until spring."),
        ("column",
         "This line mixed two columns. Output ONLY the left-column sentence.\n\n"
         "Trains leave at noon    Stock down 3%\nfrom platform four       on the morning bell",
         "Trains leave at noon from platform four"),
        ("rn-m",
         "Fix the rn/m OCR swap. Output ONLY the corrected sentence.\n\n"
         "The farner counted seven lanbs in the norning frost.",
         "The farmer counted seven lambs in the morning frost."),
        ("punct",
         "Restore punctuation. Output ONLY the corrected sentence.\n\n"
         "Please send the keys  badges and roster by Friday  not Monday",
         "Please send the keys, badges, and roster by Friday, not Monday."),
    ]
    yaml_cases = []
    for cid, prompt, expect in pairs:
        w(f"cases/ocr-repair/{cid}.txt", prompt)
        yaml_cases.append(
            f"  - id: {cid}\n"
            f"    prompt_file: cases/ocr-repair/{cid}.txt\n"
            f"    scoring: exact\n"
            f"    expect: {expect!r}\n"
            f"    tier: T2\n"
            f"    dimension: ocr-repair\n"
        )
    w(
        "batteries/ocr-repair.yaml",
        "capability: ocr-repair\n"
        "context_floor: 0\n"
        "max_tokens: 256\n"
        "cases:\n"
        + "".join(yaml_cases)
        + "weights: { quality: 1.0 }\n",
    )


def summarize_long() -> None:
    cases = [
        (
            "civic-budget",
            """Summarize the following in 5-7 sentences. Cover the vote, the dollar amounts, the timeline, the dissent, and the next public step. Do not invent numbers or speakers.

On Monday the Harborlane city council voted 5-2 to adopt a mid-year budget amendment that shifts $4.6 million from the delayed waterfront garage into a pedestrian bridge fund. Mayor Elena Voss called the move "the last chance to keep a 2027 groundbreaking." Councilmember Drew Hale, who voted no, argued the garage delay already stranded downtown retailers and that moving the money made a second failure likely.

The amendment earmarks $3.1 million for steel and caissons, $900,000 for design completion, and $600,000 for a contingency the public-works director may not tap without a further council vote. Construction is scheduled to begin in April 2027 and finish within eighteen months if the river remains below flood stage. The dissenting pair, Hale and Councilmember Jin Park, asked for a September checkpoint with an independent cost review before any steel is ordered.

Public comment ran two hours. The Harborlane Bike Coalition backed the bridge; the Water Street Merchants asked that garage planning restart in parallel. The clerk will publish the full roll call and a plain-language FAQ by Friday, and a town hall is set for the first Tuesday in October at the river library.
""",
            "Score 0-1: faithful 5-7 sentence summary that includes (1) the 5-2 vote, (2) $4.6 million shifted from the garage to the bridge, (3) April 2027 start / eighteen-month finish, (4) Hale and Park as the no votes wanting a September checkpoint, and (5) a Friday FAQ plus October town hall. No invented amounts or names.",
        ),
        (
            "lab-note",
            """Summarize the following lab note in 5-7 sentences. Include the result, the control, the failure mode, and the next experiment. Do not invent measurements.

Lab notebook, 12 August. We repeated the binder trial on batch C-17. Ceramic pellets sintered at 1180 C for four hours still cracked along the equatorial ring after 200 charge cycles. Capacity retention was 71% at cycle 200, down from 92% on the polymer-composite cells from July.

Control pellets that used the July composite (ceramic matrix plus 8% flexible polymer) did not crack; they held 90% capacity at cycle 200 under the same 1C charge. Optical inspection of C-17 shows voids at the ceramic-ceramic boundary, not at the electrode interface. We think the missing polymer is the cause, not the sinter temperature: a spare C-17 pellet sintered at 1120 C also cracked.

Next: recast C-18 with 4% polymer (half the July recipe) and cycle to 200. If it still cracks, go back to 8%. Do not raise sinter temperature until the polymer series is done. Sample IDs and raw csv files are in the shared drive under 2026-08-12-c17.
""",
            "Score 0-1: 5-7 sentences covering (1) C-17 cracked after 200 cycles with 71% retention, (2) July composite control held ~90% and did not crack, (3) voids at ceramic-ceramic boundary, (4) next step is C-18 at 4% polymer, (5) do not raise sinter temperature yet. No invented numbers.",
        ),
        (
            "outage",
            """Write a 5-7 sentence postmortem summary. Include start/end, user impact, root cause, the bad deploy, and the follow-up. Do not invent times.

Incident 4419, 9 August. From 14:12 to 16:48 UTC the checkout API returned HTTP 503 for 38% of requests in region west. Order volume dropped by about a third during the window; no payments were double-charged. On-call (Samir) rolled back deploy `checkout-2026-08-09-b` at 16:31, and error rates fell to baseline by 16:48.

Root cause: the deploy introduced a connection-pool cap of 8 on a service that runs 40 workers. Workers blocked on checkout of a pool slot; health checks started failing; the load balancer pulled healthy-enough nodes and made the remaining pool hotter. The cap was copied from a local-dev config and was not in the review checklist.

Follow-up: add a production-config lint that rejects pool size < workers, and a canary that fails the deploy if 5xx exceeds 2% for two minutes. Postmortem review is Thursday 14:00 with payments and platform.
""",
            "Score 0-1: 5-7 sentences including (1) 14:12-16:48 UTC, (2) 38% 503s in west, (3) rollback of checkout-2026-08-09-b, (4) pool cap of 8 vs 40 workers as root cause, (5) lint + canary follow-ups and Thursday review. No invented times or percentages.",
        ),
        (
            "policy",
            """Summarize this policy change in 5-7 sentences for staff who will have to follow it. Include what changed, who is affected, dates, and the exception path.

Starting 1 November 2026, Harborlane Labs will require hardware keys for all production SSH. Passwords and TOTP alone will be rejected at the bastion. The rule applies to full-time staff, contractors with production access, and the two vendor accounts used by overnight paging.

Keys must be registered in the identity portal by 15 October. People on leave that week get a written exception from their director, filed with security, lasting no more than 21 days after their return. Emergency break-glass remains the sealed laptop in the NOC; using it still requires a ticket within one hour.

Laptop fleet team will ship keys in the second week of September. Training is a 20-minute recording plus a five-question quiz. Accounts that miss the 15 October registration will be locked from the bastion until a key is enrolled — there is no weekend grace period.
""",
            "Score 0-1: 5-7 sentences covering (1) hardware keys required from 1 November 2026, (2) passwords/TOTP rejected, (3) register by 15 October, (4) leave exception via director max 21 days, (5) lockout with no weekend grace, (6) break-glass NOC laptop still needs a ticket in one hour. No invented dates.",
        ),
        (
            "trial",
            """Summarize this fictional trial note in 5-7 sentences. Include n, the primary endpoint, the result, the subgroup, and the limitation.

Harborlane Clinic enrolled 212 adults with seasonal migraine in a 12-week randomized trial of a once-weekly wearable stimulator versus a sham device. Primary endpoint: change in monthly migraine days from baseline. Active arm: -3.4 days (n=106). Sham: -1.1 days (n=106). The difference was statistically significant (p=0.01) but smaller than the 5-day drop the protocol called clinically meaningful.

A pre-specified subgroup of participants with aura (n=48 active / 51 sham) saw a -4.8 vs -1.0 day change. No serious device-related adverse events. Six people in the active arm dropped for skin irritation.

Limitation: everyone knew when the device buzzed, so blinding was weak. Authors recommend a quieter sham and a 24-week follow-up before any clinical claim.
""",
            "Score 0-1: 5-7 sentences with (1) n=212, 12 weeks, (2) primary endpoint monthly migraine days, (3) -3.4 vs -1.1 days, p=0.01, not the 5-day clinical bar, (4) aura subgroup -4.8 vs -1.0, (5) six dropouts for irritation, (6) weak blinding / need quieter sham and 24-week follow-up. No invented statistics.",
        ),
        (
            "market",
            """Summarize this market note in 5-7 sentences. Include the move, the stated cause, the numbers, and the caution.

Northreef Logistics shares fell 6.2% on Wednesday after the company cut its full-year volume forecast from 8% growth to 3% and said contract renewals in cold-chain grocery were slower than modeled. Management still guided operating margin to 11.0-11.4%, unchanged, because fuel hedges cover the next three quarters.

New refrigerated capacity in the southwest will open in January, six weeks late. The delay costs about $14 million of first-quarter revenue, not the $22 million some desks had modeled. Net cash remains $410 million. No dividend change.

The note warns that a second winter of weak grocery volumes would force a capex pause, but that is not the base case. Analyst call is Thursday 13:00 Eastern.
""",
            "Score 0-1: 5-7 sentences including (1) shares -6.2%, (2) volume guide 8%→3%, (3) margin guide unchanged 11.0-11.4% on fuel hedges, (4) southwest capacity six weeks late, ~$14M not $22M Q1 hit, (5) $410M net cash, (6) Thursday 13:00 Eastern call. No invented percentages.",
        ),
    ]
    yaml_cases = []
    for cid, prompt, rubric in cases:
        w(f"cases/summarize-long/{cid}.txt", prompt)
        yaml_cases.append(
            f"  - id: {cid}\n"
            f"    prompt_file: cases/summarize-long/{cid}.txt\n"
            f"    scoring: judge\n"
            f"    rubric: {rubric!r}\n"
            f"    tier: T3\n"
            f"    dimension: long-form\n"
        )
    w(
        "batteries/summarize-long.yaml",
        "capability: summarize-long\n"
        "context_floor: 0\n"
        "max_tokens: 1024\n"
        "cases:\n"
        + "".join(yaml_cases)
        + "weights: { quality: 1.0 }\n",
    )


def synthesize() -> None:
    # two exact grounding tasks + three judge merges
    w(
        "cases/synthesize/three-prices.txt",
        """You are given three supplier quotes. Output ONLY the lowest price as a number with two decimals, no currency symbol.

Quote A: Harborlane Steel will deliver the beams for 18400.00 including freight.
Quote B: Red Pier Metals quotes 17950.00 plus 400.00 delivery (18400.00 all-in).
Quote C: Inland Spar offers 17225.50 delivered.
""",
    )
    w(
        "cases/synthesize/agreed-date.txt",
        """Two emails. Output ONLY the meeting date in YYYY-MM-DD form that BOTH messages accept.

Email 1: I can do Tuesday 6 October or Thursday 8 October. Not the 7th.
Email 2: I am out the 6th. Thursday the 8th works. Friday the 9th also works.
""",
    )
    w(
        "cases/synthesize/reviews.txt",
        """Synthesize these three reviews into 4-6 sentences. State what all three agree on, where they split, and one thing only a single review mentions. Do not invent features.

Review 1: The mill is quiet at speed 3 and the fence stays square. Dust port is too small. Arrived two days late.
Review 2: Fence is square out of the box. Quiet enough for an apartment if you keep it at speed 3. The dust port needs an adapter. Packaging was fine.
Review 3: Quiet at low speed, screams at speed 5. Fence is square. I like the extra push stick they tossed in. Dust collection is weak.
""",
    )
    w(
        "cases/synthesize/briefing.txt",
        """Combine the field note and the lab note into one briefing of 5-7 sentences for a manager. Include only facts present in at least one source. Mark anything the sources disagree on.

Field note: The west pump tripped twice last night, both times after a 12-minute run. Operators reset it in place. No spill. They smell ozone near the cabinet.

Lab note: Vibration on the west pump bearing is 2.4x the east pump. Insulation resistance is still in spec. Ozone can come from a cracked corona ring on the VFD, which would also explain short runs. Recommend inspect the VFD before another night shift. Do not keep resetting in place.
""",
    )
    w(
        "cases/synthesize/invoice-email.txt",
        """An invoice and a follow-up email disagree. Write 4-6 sentences that (a) state both numbers, (b) say which document is later, and (c) say what still has to be confirmed. Do not pick a winner unless a document says it supersedes the other.

Invoice 7701 dated 2 August: total due $2,440.00 for 80 hours at $30.50.
Email dated 5 August from the vendor: "Invoice 7701 should have been 80 hours at $28.00, total $2,240.00. We will send a credit once you confirm the rate in the SOW."
""",
    )
    w(
        "batteries/synthesize.yaml",
        """capability: synthesize
context_floor: 0
max_tokens: 1024
cases:
  - id: three-prices
    prompt_file: cases/synthesize/three-prices.txt
    scoring: exact
    expect: '17225.50'
    tier: T2
    dimension: grounded-merge
  - id: agreed-date
    prompt_file: cases/synthesize/agreed-date.txt
    scoring: exact
    expect: '2026-10-08'
    tier: T2
    dimension: grounded-merge
  - id: reviews
    prompt_file: cases/synthesize/reviews.txt
    scoring: judge
    rubric: "Score 0-1: 4-6 sentences that (1) all three agree the fence is square and dust collection is weak, (2) note the split on noise at higher speed vs speed 3, (3) mention the push stick as a single-review detail, (4) do not invent features."
    tier: T3
    dimension: multi-source
  - id: briefing
    prompt_file: cases/synthesize/briefing.txt
    scoring: judge
    rubric: "Score 0-1: 5-7 sentences covering two trips after ~12-minute runs, no spill, ozone smell, 2.4x vibration, insulation still in spec, VFD corona-ring hypothesis, and the lab's 'do not keep resetting' recommendation. Disagreement/emphasis should be visible. No invented measurements."
    tier: T3
    dimension: multi-source
  - id: invoice-email
    prompt_file: cases/synthesize/invoice-email.txt
    scoring: judge
    rubric: "Score 0-1: states both $2,440.00 (2 Aug invoice) and $2,240.00 (5 Aug email), notes the email is later, notes a credit waits on SOW rate confirmation, and does not declare the email the legal winner. No invented totals."
    tier: T3
    dimension: conflict
weights: { quality: 1.0 }
""",
    )


def write_styles() -> None:
    formal = [
        (
            "meeting-request",
            """Write a short formal email (120-180 words) from Alex Chen, operations, to Dr. Priya Raman requesting a 30-minute meeting the week of 12 October to review the west-pump vibration data before the next night shift. Offer two windows: Tuesday 10:00 or Thursday 14:00. Tone: polite, specific, no slang, no exclamation marks. Output ONLY the email body plus a subject line as the first line starting with Subject:""",
            "Score 0-1: has a Subject: line; names Alex Chen and Dr. Priya Raman; asks for 30 minutes the week of 12 October; offers Tuesday 10:00 and Thursday 14:00; mentions west-pump vibration / night shift; formal tone with no slang or exclamation marks; roughly 120-180 words.",
        ),
        (
            "policy-notice",
            """Write a one-page-or-shorter staff notice announcing that hardware keys are required for production SSH from 1 November 2026, with registration by 15 October. Mention lockout after that date and the director-filed leave exception (max 21 days after return). Audience: mixed technical staff. Output ONLY the notice.""",
            "Score 0-1: states 1 November 2026 start, 15 October registration, lockout if missed, and the 21-day director leave exception. Readable as a notice, not a joke or a chat message. Does not invent extra penalties.",
        ),
        (
            "complaint",
            """Write a formal complaint letter (150-220 words) to Red Pier Metals about invoice 7701: billed $2,440.00 at $30.50/hour but the SOW rate is $28.00. Ask for a corrected invoice and a response by 20 August. Do not threaten legal action. Output ONLY the letter.""",
            "Score 0-1: names invoice 7701, both rates/totals, asks for a corrected invoice by 20 August, remains formal, does not threaten legal action, does not invent purchase-order numbers.",
        ),
        (
            "apology",
            """Write a formal customer apology (120-180 words) for checkout outage 4419 on 9 August, 14:12-16:48 UTC, which returned HTTP 503 for some west-region checkouts. No payments were double-charged. State the rollback and that a canary will block a repeat. Do not blame a person. Output ONLY the email.""",
            "Score 0-1: apologizes; includes 9 August and the 14:12-16:48 UTC window; says no double charges; mentions rollback and a future canary; does not name or blame an employee; formal register.",
        ),
    ]
    personal = [
        (
            "thanks",
            """Write a warm personal thank-you note (80-140 words) from Sam to Leila for covering the Friday night shift so Sam could meet a delayed train. Mention the extra key left on the bench. Casual but not sloppy. Output ONLY the note.""",
            "Score 0-1: from Sam to Leila; thanks her for covering Friday night; mentions the delayed train and the extra key on the bench; warm/personal tone; 80-140 words; no corporate jargon.",
        ),
        (
            "invite",
            """Write a personal invitation (90-150 words) to a Saturday 10 October picnic at River Library lawn, noon to 3, bring a side dish, kids welcome, rain moves it under the colonnade. From Jordan to a friend named Mei. Output ONLY the invitation.""",
            "Score 0-1: Saturday 10 October, River Library lawn, noon-3, side dish, kids welcome, rain plan under the colonnade, from Jordan to Mei. Sounds like a friend, not a press release.",
        ),
        (
            "check-in",
            """Write a short personal check-in message (70-120 words) from Priya to Tom after his load-test week. Ask how the suite went, do not demand a report, offer to bring coffee on Thursday. Output ONLY the message.""",
            "Score 0-1: Priya to Tom; references the load-test week; asks how it went without demanding a report; offers coffee Thursday; personal rather than managerial.",
        ),
        (
            "welcome",
            """Write a personal welcome note (80-130 words) to a new teammate, Nia, joining the night-shift pump crew. Mention the sealed break-glass laptop in the NOC exists but they will not need it in week one. Friendly, not sarcastic. Output ONLY the note.""",
            "Score 0-1: welcomes Nia to the night-shift pump crew; mentions the NOC break-glass laptop and that week one should not need it; friendly not sarcastic; 80-130 words.",
        ),
    ]
    scientific = [
        (
            "abstract",
            """Write a 120-180 word structured abstract (Background / Methods / Results / Limitation) for a fictional 12-week randomized trial: n=212 adults with seasonal migraine, wearable stimulator vs sham, primary endpoint monthly migraine days, active -3.4 vs sham -1.1 (p=0.01), not the 5-day clinically meaningful bar. Weak blinding. Output ONLY the abstract.""",
            "Score 0-1: 120-180 words; uses the four headings; reports n=212, 12 weeks, -3.4 vs -1.1 days, p=0.01, 5-day clinical bar missed, weak blinding. Hedged scientific tone, no marketing language, no invented stats.",
        ),
        (
            "methods",
            """Write a methods paragraph (100-160 words) describing how ceramic pellets were sintered at 1180 C for four hours and cycled 200 times at 1C, with a polymer-composite control at 8% polymer. State that C-17 had no polymer. Do not claim the cause. Output ONLY the paragraph.""",
            "Score 0-1: includes 1180 C / four hours / 200 cycles / 1C / 8% polymer control / C-17 without polymer. Does not leap to a causal claim. Methods register, past tense.",
        ),
        (
            "claim",
            """Rewrite this overclaimed sentence as a cautious scientific claim of 2-4 sentences, keeping every number, adding the limitation of weak blinding: 'Our wearable cures migraine, cutting days by 3.4 versus 1.1 sham (p=0.01) in 212 adults.' Output ONLY the rewrite.""",
            "Score 0-1: drops 'cures'; keeps 3.4 vs 1.1, p=0.01, n=212; mentions weak blinding; 2-4 sentences; no new numbers.",
        ),
        (
            "define",
            """In 80-130 words, define 'connection-pool cap' for a mixed engineering/science audience using the outage fact that a cap of 8 with 40 workers caused checkout 503s. Do not blame a person. Output ONLY the definition.""",
            "Score 0-1: defines the term; uses cap 8 vs 40 workers and 503s as the illustration; no personal blame; 80-130 words; precise rather than metaphorical.",
        ),
    ]

    def dump(capability: str, dimension: str, rows: list[tuple[str, str, str]], max_tokens: int = 1024) -> None:
        yaml_cases = []
        for cid, prompt, rubric in rows:
            w(f"cases/{capability}/{cid}.txt", prompt)
            yaml_cases.append(
                f"  - id: {cid}\n"
                f"    prompt_file: cases/{capability}/{cid}.txt\n"
                f"    scoring: judge\n"
                f"    rubric: {rubric!r}\n"
                f"    tier: T2\n"
                f"    dimension: {dimension}\n"
            )
        w(
            f"batteries/{capability}.yaml",
            f"capability: {capability}\n"
            f"context_floor: 0\n"
            f"max_tokens: {max_tokens}\n"
            "cases:\n"
            + "".join(yaml_cases)
            + "weights: { quality: 1.0 }\n",
        )

    dump("write-formal", "formal-register", formal)
    dump("write-personal", "personal-register", personal)
    dump("write-scientific", "scientific-register", scientific)


def code_transform() -> None:
    # --- prompts ---
    w(
        "cases/code-transform/loop-to-comp.txt",
        """Rewrite squares(n) as a list comprehension. Keep the same behavior, including squares(0) -> [] and rejecting negative n with ValueError. Output ONLY the function.

def squares(n):
    if n < 0:
        raise ValueError("n")
    out = []
    for i in range(n):
        out.append(i * i)
    return out
""",
    )
    w(
        "cases/code-transform/is-none.txt",
        """Rewrite so every `== None` or `!= None` becomes `is None` / `is not None`. Output ONLY the function.

def label(value):
    if value == None:
        return "missing"
    if value != None and value == "":
        return "empty"
    return "ok"
""",
    )
    w(
        "cases/code-transform/typed-add.txt",
        """Add Python 3 type hints: a and b are int, return int. Do not change behavior. Output ONLY the function.

def add(a, b):
    return a + b
""",
    )
    w(
        "cases/code-transform/dict-get.txt",
        """Rewrite the lookup to use dict.get. Same behavior, including default 0. Output ONLY the function.

def stock_of(table, sku):
    if sku in table:
        return table[sku]
    return 0
""",
    )
    w(
        "cases/code-transform/enumerate-index.txt",
        """Rewrite the loop to use enumerate instead of range(len(...)). Same return value. Output ONLY the function.

def first_space(text):
    for i in range(len(text)):
        if text[i] == " ":
            return i
    return -1
""",
    )
    w(
        "cases/code-transform/join-chars.txt",
        """Rewrite so the string is built with str.join, not repeated +=. Same behavior. Output ONLY the function.

def take_digits(text):
    out = ""
    for ch in text:
        if ch.isdigit():
            out += ch
    return out
""",
    )
    w(
        "cases/code-transform/guard-clause.txt",
        """Flatten the nested ifs with guard clauses. Same return values. Output ONLY the function.

def access(user, flag):
    if user is not None:
        if flag:
            if user.get("active"):
                return "ok"
            else:
                return "inactive"
        else:
            return "denied"
    else:
        return "missing"
""",
    )
    w(
        "cases/code-transform/unpack-swap.txt",
        """Rewrite the swap to use tuple unpacking (a, b = b, a). Output ONLY the function.

def swap_pair(a, b):
    tmp = a
    a = b
    b = tmp
    return a, b
""",
    )
    w(
        "cases/code-transform/f-string.txt",
        """Rewrite the % formatting as an f-string. Same return value. Output ONLY the function.

def greet(name, n):
    return "hi %s, you have %d waiting" % (name, n)
""",
    )
    w(
        "cases/code-transform/print-to-return.txt",
        """This function prints a total. Change it to RETURN the integer total instead of printing. Output ONLY the function.

def line_total(qty, price):
    print(qty * price)
""",
    )

    hidden = {
        "loop-to-comp": '''
def check(ns):
    f = ns.get("squares")
    if not callable(f):
        return [False] * 6
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    def raises(n):
        try:
            f(n)
            return False
        except ValueError:
            return True
        except Exception:
            return False
    return [
        t(lambda: f(0) == []),
        t(lambda: f(1) == [0]),
        t(lambda: f(4) == [0, 1, 4, 9]),
        t(lambda: raises(-1)),
        t(lambda: raises(-3)),
        t(lambda: f(5) == [0, 1, 4, 9, 16]),
    ]
''',
        "join-chars": '''
def check(ns):
    f = ns.get("take_digits")
    if not callable(f):
        return [False] * 6
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    return [
        t(lambda: f("") == ""),
        t(lambda: f("ab") == ""),
        t(lambda: f("a1b2") == "12"),
        t(lambda: f("2026") == "2026"),
        t(lambda: f("x0y") == "0"),
        t(lambda: f("no-digits!") == ""),
    ]
''',
        "guard-clause": '''
def check(ns):
    f = ns.get("access")
    if not callable(f):
        return [False] * 6
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    return [
        t(lambda: f(None, True) == "missing"),
        t(lambda: f({"active": True}, False) == "denied"),
        t(lambda: f({"active": False}, True) == "inactive"),
        t(lambda: f({"active": True}, True) == "ok"),
        t(lambda: f({}, True) == "inactive"),
        t(lambda: f(None, False) == "missing"),
    ]
''',
        "print-to-return": '''
def check(ns):
    f = ns.get("line_total")
    if not callable(f):
        return [False] * 5
    def t(thunk):
        try:
            return bool(thunk())
        except Exception:
            return False
    return [
        t(lambda: f(0, 10) == 0),
        t(lambda: f(3, 5) == 15),
        t(lambda: f(2, -4) == -8),
        t(lambda: f(10, 0) == 0),
        t(lambda: isinstance(f(1, 1), int) or isinstance(f(1, 1), float)),
    ]
''',
    }
    yaml_cases = []
    mapping = [
        ("loop-to-comp", "code-exec", "T2", "behavior-preserving-refactor", None, None),
        ("is-none", "regex", "T1", "surface-constraints", r"is not None|is None", None),
        ("typed-add", "regex", "T1", "surface-constraints", r"def add\(a:\s*int,\s*b:\s*int\)\s*->\s*int", None),
        ("dict-get", "regex", "T2", "stdlib-api-use", r"\.get\(", None),
        ("enumerate-index", "regex", "T2", "stdlib-api-use", r"enumerate\(", None),
        ("join-chars", "code-exec", "T2", "behavior-preserving-refactor", None, None),
        ("guard-clause", "code-exec", "T3", "behavior-preserving-refactor", None, None),
        ("unpack-swap", "regex", "T1", "surface-constraints", r"a,\s*b\s*=\s*b,\s*a|b,\s*a\s*=\s*a,\s*b", None),
        ("f-string", "regex", "T1", "surface-constraints", 'f"', None),
        ("print-to-return", "code-exec", "T2", "bug-fix", None, None),
    ]
    for cid, scoring, tier, dim, pattern, _ in mapping:
        if scoring == "code-exec":
            body = hidden[cid].lstrip()
            tests = f"# {canary_for(cid)}\n{body}"
            w(f"cases/code-transform/tests/{cid}.py", tests)
            extra = f"    tests_file: cases/code-transform/tests/{cid}.py\n"
        else:
            extra = "    pattern: '" + pattern.replace("'", "''") + "'\n"
        yaml_cases.append(
            f"  - id: {cid}\n"
            f"    prompt_file: cases/code-transform/{cid}.txt\n"
            f"    scoring: {scoring}\n"
            f"{extra}"
            f"    tier: {tier}\n"
            f"    dimension: {dim}\n"
        )
    w(
        "batteries/code-transform.yaml",
        "capability: code-transform\n"
        "context_floor: 0\n"
        "max_tokens: 1024\n"
        "cases:\n"
        + "".join(yaml_cases)
        + "weights: { quality: 1.0 }\n",
    )

    # reference / wrong solutions for code-exec prove-itself tests
    w(
        "cases/code-transform/tests/reference/loop-to-comp.ref.py",
        "def squares(n):\n    if n < 0:\n        raise ValueError('n')\n    return [i * i for i in range(n)]\n",
    )
    w(
        "cases/code-transform/tests/reference/loop-to-comp.wrong.py",
        "def squares(n):\n    return [i * i for i in range(n)]\n",
    )
    w(
        "cases/code-transform/tests/reference/join-chars.ref.py",
        "def take_digits(text):\n    return ''.join(ch for ch in text if ch.isdigit())\n",
    )
    w(
        "cases/code-transform/tests/reference/join-chars.wrong.py",
        "def take_digits(text):\n    return ''.join(ch for ch in text if ch.isalpha())\n",
    )
    w(
        "cases/code-transform/tests/reference/guard-clause.ref.py",
        "def access(user, flag):\n"
        "    if user is None:\n        return 'missing'\n"
        "    if not flag:\n        return 'denied'\n"
        "    if not user.get('active'):\n        return 'inactive'\n"
        "    return 'ok'\n",
    )
    w(
        "cases/code-transform/tests/reference/guard-clause.wrong.py",
        "def access(user, flag):\n"
        "    if user is None:\n        return 'missing'\n"
        "    if not flag:\n        return 'denied'\n"
        "    return 'ok'\n",
    )
    w(
        "cases/code-transform/tests/reference/print-to-return.ref.py",
        "def line_total(qty, price):\n    return qty * price\n",
    )
    w(
        "cases/code-transform/tests/reference/print-to-return.wrong.py",
        "def line_total(qty, price):\n    return qty + price\n",
    )


def main() -> None:
    prompt_lab()
    ocr_repair()
    summarize_long()
    synthesize()
    write_styles()
    code_transform()
    print("wrote prompt-lab + job batteries")


if __name__ == "__main__":
    main()
