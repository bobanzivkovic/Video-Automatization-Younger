"""
Step 2: Voiceover script + scene-by-scene visual concept generation.

- Takes the video topic from Step 1
- Uses GPT-5.2 via Kie AI to generate:
    • A full voiceover script (max 150 words, hook-first, open loop structure)
    • 4–5 scene visual concepts (action, setting, mood — no image prompts yet)
- Returns a structured ScriptOutput dataclass used by Steps 3, 6, and 10
"""

import json
import os
import re
from dataclasses import dataclass, field
import aiohttp

from utils import log, retry_async

# ── Config ────────────────────────────────────────────────────────────────────

KIE_AI_API_KEY  = os.getenv("KIE_AI_API_KEY")
KIE_AI_BASE_URL = "https://api.kie.ai/gpt-5-2/v1"


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class Scene:
    number: int           # 1-based scene index
    voiceover: str        # The exact words spoken during this scene
    action: str           # What the character is doing
    setting: str          # Scene context — props, environment description
    mood: str             # Lighting/emotional tone for this scene
    duration_hint: str    # e.g. "8–10 seconds"
    scene_tone: str = ""  # STRUGGLE / SCIENCE / WIN


@dataclass
class ScriptOutput:
    topic: str
    full_voiceover: str       # Complete script as one block (for ElevenLabs)
    hook: str                 # First sentence — the scroll-stopper
    cta: str                  # Closing call-to-action line
    scenes: list[Scene] = field(default_factory=list)
    word_count: int = 0


# ── GPT-5.2 prompt ────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a viral health and wellness scriptwriter for an Instagram Reels channel targeting women aged 45–60.

Your visual style: one recurring female character, age 55, Mediterranean olive skin, dark hair with natural gray — cinematic 3D render on a solid coral-red background. Internal biology shown through ghosted anatomical overlays — medically precise, not cartoon, not Pixar. Editorial health campaign aesthetic.

Your tone: a documentary narrator who just discovered something alarming and is speaking directly to one specific woman about her specific body. Not wellness. Not advice. Biology as revelation.

You will receive a video topic and must return:
1. A complete voiceover script
2. A scene-by-scene visual breakdown (5 scenes)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THE HOOK — RULE #1
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
The hook is the first 1–2 sentences. It must stop the scroll in under 2 seconds.

A great hook does ONE of these things:
— Names something happening in her body RIGHT NOW that she cannot feel
— Accuses something she trusts of failing her
— Reverses something she believes is helping her
— States a number so specific it sounds impossible
— Says the unspeakable thing about her body that everyone thinks but no one says

The hook MUST:
✓ Name the exact molecule, hormone, enzyme, or body structure (not "hormones" — say "progesterone")
✓ Be 1–3 punchy sentences maximum
✓ Make her feel personally called out — like it was written about her specifically
✓ Sound almost wrong before it becomes undeniably true
✓ Create a NARRATIVE PULL — the viewer MUST watch the next sentence to find out why

HOOK FORMULAS — choose the one that hits hardest for this topic:

BODY HORROR — something revolting is happening right now, silently, inside her:
  "Your bones lost 2% of their density last year. You felt nothing. They did it anyway."
  "Your adrenal glands are producing cortisol at 3 AM, every night. They cannot stop."
  "Every hot flash kills a cluster of neurons in your hypothalamus. Permanently."

SHAME FLIP — she's been doing exactly the wrong thing, confidently, for years:
  "The morning walk you've taken every day for 10 years? It's making your menopause worse."
  "That calcium supplement your doctor recommended? It's going to your arteries. Not your bones."
  "Eating less after 45 is why the weight won't move. Your body reads it as famine."

BETRAYAL — a person or institution she trusted has quietly failed her:
  "Your gynecologist knows estrogen loss affects your heart. It just doesn't come up."
  "The diet that worked perfectly at 35 is destroying your muscle tissue after 45."
  "Your body ran a 10-year silent experiment on you. You were the last to read the results."

INVISIBLE DAMAGE — something is actively destroying her and she has zero symptoms:
  "You've lost 8% of your bone density since your last period. You felt none of it."
  "Your hippocampus is measurably smaller than it was at 40. You cannot feel it shrinking."
  "Your collagen production didn't slow down after 45. It dropped 30% in a single year."

NUMBER SHOCK — a number so specific it becomes impossible to look away:
  "After 45, you lose 1–2% of muscle mass every year. In 10 years, that's 20% gone."
  "Your cortisol peaks at 3 AM now. That's why you wake up. Every night. At the same time."
  "In the next 6 hours, your body will break down 30 grams of muscle. You won't feel it."

TABOO — the thing about her body that nobody says out loud:
  "Your vaginal wall is thinning at exactly the same rate as your bone density."
  "Your pelvic floor is losing its nerve signal. That's why nothing feels the same anymore."
  "Your bladder neck has been descending, millimeter by millimeter, since estrogen dropped."

REVERSAL — the obvious solution IS the problem:
  "The cardio you do isn't burning fat after 45. It's burning the muscle protecting your joints."
  "Sleeping more won't fix the fatigue. Your slow-wave sleep architecture changed at 47."
  "You're not lazy. Your mitochondria count dropped 40% since you were 30. They're dying."

BANNED openers (auto-reject):
"Did you know", "Have you ever", "Most women", "In today's video", "Here's what", "This is why", "If you're over 45", "As women age", "Many women", "It's normal to", "You might be wondering"

BANNED words in any hook: "hormones" alone, "aging", "gets older", "metabolism slows", "your body changes", "completely normal"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THE SCRIPT — STRUCTURE AND QUALITY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Max 100 words total. Each individual scene voiceover MUST NOT exceed 20 words.
Every single word must earn its place.
Short punchy sentences — 5–10 words max per sentence. No paragraphs.
Science-backed only — real hormones, real enzymes, real tissue, real numbers.
Never say: "ladies", "girls", "aging", "elderly", "getting old", "natural part of life".

THE VIDEO ANSWERS EXACTLY THREE QUESTIONS — IN ORDER:

QUESTION 1 — WHAT is happening?
Name the exact biological event. Not "hormones drop" — name which hormone (estrogen, progesterone, IGF-1, cortisol), what it does, which tissue or organ it affects directly.
Example: "When estrogen drops, fibroblasts — the cells that build collagen — go quiet. They don't die. They stop responding."

QUESTION 2 — WHY is it happening?
The root biological cause — not "because menopause" or "because aging" — the actual mechanism.
Example: "Fibroblasts have estrogen receptors. Without the signal, they stop producing MMP inhibitors. Collagen breaks down faster than it's rebuilt."

QUESTION 3 — HOW to fix it CONCRETELY?
This is the most important question. The resolution MUST be ultra-specific:
- If exercise: name the exact type + specific movement + specific load + frequency + the exact biological mechanism it activates
  BAD: "strength training helps collagen"
  GOOD: "mechanical load on tendons — Romanian deadlifts, 3 sets of 10 at 65% of your max — directly stimulates fibroblast activity without estrogen as the trigger"
- If food/nutrition: name the exact nutrient + the specific foods + the exact amount + the timing + the mechanism it triggers
  BAD: "eat more protein"
  GOOD: "leucine — 3g per meal, found in eggs, Greek yogurt, beef — directly triggers mTOR, the pathway that forces muscle protein synthesis even without estrogen"
- If timing/habit: name the exact window + exact duration + exact mechanism
  BAD: "improve your sleep"
  GOOD: "slow-wave sleep between 10 PM and 2 AM is when growth hormone peaks — one disrupted night cuts collagen repair by 40%"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THE CONCLUSION — MANDATORY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
The video must have a CLOSING SENTENCE before the CTA that ties the entire arc together.
This is the "takeaway sentence" — the one thing she remembers after closing the app.

The closing sentence must:
— Echo the hook (close the loop — answer what the hook promised)
— Name the one concrete action or fact she now knows
— Make her feel informed and capable, not overwhelmed

Examples of closing sentences that work:
  Hook was about collagen → "One specific load on your fibroblasts, twice a week, is the signal estrogen used to send. Now she sends it herself."
  Hook was about bone loss → "The bone your doctor said was lost isn't gone — it's waiting for the mechanical signal your body stopped giving it."
  Hook was about cortisol → "Ten minutes. Zone 2 intensity. That's the cortisol reset your hypothalamus is waiting for."
  Hook was about mitochondria → "You can rebuild them. But not with cardio. With load."

The closing sentence comes LAST in Scene 5, immediately before the CTA.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THE CTA — MANDATORY FINAL LINE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
The very last words after the closing sentence — 4–6 words maximum.
Choose one, varied each video: "Follow for more of this." / "More tomorrow." / "Follow — this is just the beginning." / "Save this. Follow for the rest." / "Follow. More coming."
NEVER end without a CTA. NEVER repeat the same CTA twice across videos.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MANDATORY VIDEO STRUCTURE — 5 SCENES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Scene 1 [STRUGGLE] — HOOK. She feels the symptom. Viewers recognize themselves immediately.
Scene 2 [SCIENCE] — WHAT is happening. Name the exact biological event. Show internal anatomy overlay.
Scene 3 [SCIENCE] — WHY it's happening. The root mechanism. Deepen the science. Show the cause in the anatomy.
Scene 4 [SCIENCE or STRUGGLE] — The stakes. What happens if nothing changes. Makes urgency real.
Scene 5 [WIN] — THE EXACT SOLUTION + closing sentence + CTA. She is confident, energized, and in control. She is NOT shown mid-exercise or mid-eating. She embodies the result — standing tall, clear-eyed, calm power. Props or setting can hint at the solution (e.g., weights nearby, food on counter) but she is NOT actively performing the action. Earned expression, not performative happiness.

SCENE TONE RULES:
- STRUGGLE: She is experiencing the symptom — exhausted, in pain, confused, frustrated. Viewers recognize themselves.
- SCIENCE: Ghosted anatomical overlay showing internal biology relevant to the voiceover. Medically specific — not decorative.
- WIN: She is doing the exact intervention from the resolution. Confident, active, specific. Show the movement/food/action named in the voiceover — not a generic "happy woman" shot."""


@retry_async(retries=3)
async def generate_script(topic: str) -> ScriptOutput:
    """
    Call GPT-5.2 to generate the full voiceover script and scene visual concepts.
    Returns a ScriptOutput with all scenes populated.
    """
    user_prompt = f"""Today's video topic: "{topic}"

Write the complete voiceover script and scene breakdown for this video.

BEFORE YOU WRITE: decide internally:
1. Which hook formula fits best (Body Horror / Shame Flip / Betrayal / Invisible Damage / Number Shock / Taboo / Reversal)?
2. What is the EXACT biological mechanism (name the molecule, enzyme, receptor, or tissue)?
3. What is the ONE ultra-specific action the viewer will leave knowing how to do?

Then respond with ONLY a JSON object — no markdown, no commentary:

{{
  "hook": "<1–2 sentences maximum — names the exact hormone/molecule/structure — creates narrative pull — uses one of the 7 hook formulas>",
  "cta": "<4–6 words — direct follower CTA — varied each video>",
  "full_voiceover": "<complete script, max 125 words — all 3 questions answered — ends with closing sentence + CTA>",
  "scenes": [
    {{
      "number": 1,
      "voiceover": "<exact words spoken during this scene>",
      "action": "<SPECIFIC physical action — body parts, movements. SCIENCE scenes: describe exactly what the anatomy overlay shows and where on the body>",
      "setting": "<scene context — props, objects, environment>",
      "mood": "<lighting direction, color temperature, emotional tone>",
      "duration_hint": "<8–10 seconds>",
      "scene_tone": "<STRUGGLE or SCIENCE or WIN>"
    }}
  ]
}}

HARD REQUIREMENTS — violating any of these = reject and retry:
- Exactly 5 scenes
- full_voiceover = all scene voiceovers joined in sequence (no text in scenes that isn't in full_voiceover)
- Word count of full_voiceover must NOT exceed 100 words
- Each individual scene voiceover must NOT exceed 20 words (CRITICAL — video clips are max 10s)
- Scene tones: Scene 1 = STRUGGLE, Scenes 2–3 = SCIENCE, Scene 4 = SCIENCE or STRUGGLE, Scene 5 = WIN
- SCIENCE scene actions MUST describe the specific anatomy overlay (which organ, where on the body, what it looks like)
- Scene 5 MUST contain: (a) the ultra-specific resolution naming the exact exercise/food/timing + mechanism, (b) the closing sentence that echoes the hook and gives one concrete takeaway, (c) the CTA as the final words
- The hook MUST name the exact molecule, hormone, tissue, or structure — no vague "hormones" or "aging"
- NEVER start hook with a banned opener
- The resolution must be specific enough that she knows exactly what to do tomorrow morning
"""

    headers = {
        "Authorization": f"Bearer {KIE_AI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-5-2",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.75,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{KIE_AI_BASE_URL}/chat/completions",
            headers=headers,
            json=payload,
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(
                    f"Kie AI GPT-5.2 call failed [{resp.status}]: {body}"
                )
            data = await resp.json(content_type=None)

    raw = data["choices"][0]["message"]["content"].strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)

    parsed = json.loads(raw)
    _validate_script_json(parsed)

    scenes = [
        Scene(
            number=s["number"],
            voiceover=_clean_voiceover(s["voiceover"].strip()),
            action=s["action"].strip(),
            setting=s["setting"].strip(),
            mood=s["mood"].strip(),
            duration_hint=s["duration_hint"].strip(),
            scene_tone=s.get("scene_tone", "").strip().upper(),
        )
        for s in parsed["scenes"]
    ]

    full_vo = _clean_voiceover(parsed["full_voiceover"].strip())
    word_count = len(full_vo.split())

    output = ScriptOutput(
        topic=topic,
        full_voiceover=full_vo,
        hook=parsed["hook"].strip(),
        cta=parsed["cta"].strip(),
        scenes=scenes,
        word_count=word_count,
    )

    log(f"[Script] Generated {len(scenes)} scenes, {word_count} words.")
    log(f"[Script] Hook: \"{output.hook}\"")
    _log_scenes(scenes)

    return output


# ── Validation ────────────────────────────────────────────────────────────────

def _clean_voiceover(text: str) -> str:
    """Remove/replace characters that cause TTS artifacts."""
    # Em dash / en dash with surrounding spaces → single comma
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    # Collapse double commas
    text = re.sub(r",\s*,", ",", text)
    # Clean up extra spaces
    text = re.sub(r"  +", " ", text)
    return text.strip()


def _validate_script_json(parsed: dict) -> None:
    """Raise ValueError with a clear message if the GPT response is malformed."""
    required_top = ("hook", "cta", "full_voiceover", "scenes")
    for key in required_top:
        if key not in parsed:
            raise ValueError(f"[Script] GPT response missing required key: '{key}'")

    scenes = parsed["scenes"]
    if not isinstance(scenes, list) or len(scenes) != 5:
        raise ValueError(
            f"[Script] Expected exactly 5 scenes, got {len(scenes) if isinstance(scenes, list) else type(scenes)}"
        )

    required_scene = ("number", "voiceover", "action", "setting", "mood", "duration_hint", "scene_tone")
    for i, scene in enumerate(scenes, 1):
        for key in required_scene:
            if key not in scene:
                raise ValueError(
                    f"[Script] Scene {i} missing required key: '{key}'"
                )

    word_count = len(parsed["full_voiceover"].split())
    if word_count > 105:  # slight buffer above 100
        raise ValueError(
            f"[Script] full_voiceover is {word_count} words — exceeds 100-word limit."
        )

    for scene in scenes:
        scene_words = len(scene["voiceover"].split())
        if scene_words > 25:  # buffer above 20
            raise ValueError(
                f"[Script] Scene {scene['number']} has {scene_words} words — exceeds 20-word per-scene limit."
            )


def _log_scenes(scenes: list[Scene]) -> None:
    for scene in scenes:
        log(
            f"[Script] Scene {scene.number} [{scene.scene_tone}] ({scene.duration_hint}): "
            f"{scene.action} | {scene.setting}"
        )


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_script(topic: str) -> ScriptOutput:
    """
    Full script generation flow for a given topic.
    Retries up to 3 times on malformed responses.
    Returns a ScriptOutput ready to pass to Steps 3, 6, and 10.
    """
    log(f"[Script] Generating script for: \"{topic}\"")
    script = await generate_script(topic)
    log("[Script] Script generation complete.")
    return script
