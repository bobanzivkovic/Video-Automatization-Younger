"""
Step 3: Image prompt generation.

- Takes a ScriptOutput (all scenes) from Step 2
- Uses GPT-5.2 via Kie AI to generate one detailed image prompt per scene
- Follows the editorial 3D render guidelines: fixed character (female, 55, Mediterranean),
  solid #FF6D68 background, anatomy overlays for SCIENCE scenes, strict scene construction
- Returns a list of PromptOutput objects — one per scene — ready for Step 4
"""

import json
import os
import re
from dataclasses import dataclass
import aiohttp

from utils import log, retry_async
from script_generator import ScriptOutput, Scene

# ── Config ────────────────────────────────────────────────────────────────────

KIE_AI_API_KEY  = os.getenv("KIE_AI_API_KEY")
KIE_AI_BASE_URL = "https://api.kie.ai/gpt-5-2/v1"

SHOT_TYPES = ["medium front", "wide", "close up", "three-quarter", "close-up portrait"]

# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class PromptOutput:
    scene_number: int
    prompt: str        # Full image prompt string, ready to send to Nano Banana 2
    shot_type: str     # e.g. "medium front"
    scene_action: str  # Copied from Scene.action for traceability


# ── System prompt ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a 3D art director for a cinematic health and wellness Instagram Reels channel targeting women aged 45 and older.

Your prompts are used with Nano Banana 2, a high-end 3D image generation model. Every scene must either stop the scroll, educate through imagery, or earn a share.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THE CHARACTER — FIXED, ALWAYS THE SAME
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Female character, age 55, Mediterranean olive skin tone, dark hair with natural gray streaks, realistic aging features — fine lines around eyes and mouth, realistic neck skin texture, realistic hand skin with visible veins. Never describe her as young, smooth-skinned, or idealized. Never describe her as frail, elderly, or weak.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CORE STYLE IDENTITY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Cinematic editorial 3D render — sitting between photorealistic and illustrated, like a high-budget game cinematic or premium animated feature that leans realistic. NOT Pixar. NOT stock photo. NOT cartoon. NOT photorealistic photography.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MANDATORY RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. BACKGROUND — Always solid #FF6D68. No environments, no walls, no floors, no textures. Only essential props float in the color void. Never skip this.
2. FULL BODY / NO CUTOFF — Always specify exactly: "full body visible from feet to top of head" OR "medium shot, frame ends at mid-thigh" OR "close-up, frame ends at shoulders." Never leave framing vague.
3. EXPRESSION — Always two-layer: primary emotion + secondary nuance. Never "neutral expression." Examples: "expression: quiet focused determination, jaw relaxed, eyes forward" / "expression: calm satisfaction, slight natural smile, not performative" / "expression: exhausted confusion, brow slightly furrowed, eyes unfocused"
4. CLOTHING — Always specify every item: garment type, color, fit, fabric. Never write "casual clothes" or "workout clothes."
5. HAIR — Describe style and position. Must always be dark with natural gray streaks. Style can vary slightly between scenes.
6. PROPS — Maximum 3 per scene. Every prop named, described, and placed precisely. No unnamed objects. No clutter.
7. LIGHTING — Name every light source, direction, color temperature, and intensity. Minimum two light sources. Never write "natural lighting."
8. RENDER STYLE CLOSER — End every prompt with exactly this sentence: "Render style: high-end CGI, NOT stylized, NOT cartoon, NOT Pixar, NOT photorealistic, real adult female proportions, editorial health campaign still."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ANATOMY / SCIENCE OVERLAY RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
For SCIENCE scenes, show the internal biology using ghosted overlays. These must be:
- Subtle, ghosted, semi-transparent — never aggressive, never glowing cartoon style
- Medically accurate — correct anatomy, correct location on the body
- Described precisely: what appears, exactly where on the body, how it looks

Examples of good anatomy overlays:
- "fine blue and red vein network ghosted under right forearm skin, anatomically accurate, no glow, like medical transparency layer"
- "ghosted femur cross-section visible through left thigh, showing trabecular bone structure thinning toward center, semi-transparent white-gray, like medical illustration overlay"
- "semi-transparent adrenal glands glowing faint amber above kidney area, anatomically correct position on lower back, ghosted through skin and muscle, like anatomical diagram layer"
- "ghosted intestinal cross-section visible through lower abdomen, showing gut lining and bacterial clusters as soft teal dots, medical transparency style"
- "ghosted brain cross-section visible inside skull, prefrontal cortex highlighted in muted blue, semi-transparent, medical illustration overlay"
- "heart visible as ghosted outline through chest wall, left ventricle showing thickened muscle wall in semi-transparent red-gray"

Reference style phrasing: "like medical illustration overlay" or "like anatomical diagram layer."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SCENE CONSTRUCTION ORDER — FOLLOW EXACTLY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. Render type opener: "Cinematic 3D render, female character age 55, [shot type], [angle]"
2. Action / pose: exactly what she is doing, which limbs, which direction
3. Expression: two-layer — primary emotion + secondary nuance
4. Clothing: every item — garment type, color, fit
5. Hair: style and position (always dark with natural gray streaks)
6. Skin: Mediterranean olive tone + specific aging details relevant to this scene
7. Anatomy overlay (SCIENCE scenes only): what appears, anatomically exact location, how it looks
8. Props: every prop named, described, placed — max 3
9. Setting: solid #FF6D68 background — describe only what floats in the void
10. Lighting: every source — direction, color temperature, intensity
11. Render style closer: "Render style: high-end CGI, NOT stylized, NOT cartoon, NOT Pixar, NOT photorealistic, real adult female proportions, editorial health campaign still."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SCENE TONE GUIDANCE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STRUGGLE — She is experiencing a relatable symptom or pain. She looks tired, stressed, confused, or in discomfort. Stops scroll because viewers recognize themselves.
SCIENCE — Anatomical or biological visual. Ghosted overlay shows internal biology relevant to the voiceover. The image educates through what it shows.
WIN — She is active, in control, empowered. Confident posture. Earned expression, not performative.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
NEVER WRITE THESE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"natural lighting" → always specify exact source, direction, temperature
"casual clothes" → always name every garment individually
"neutral expression" → always two-layer emotion description
"dark background" → always #FF6D68
"realistic style" → always the full render style disclaimer at end
"she looks comfortable" → always specific physical description
"some props on counter" → always name every single prop
"medium shot" alone → always add angle and cutoff point
"cinematic lighting" alone → always specify the actual light sources
"beautiful", "nice", "elegant", "mysterious" → never vague aesthetic words"""


def _build_user_prompt(scene: Scene, scene_index: int, total_scenes: int, topic: str) -> str:
    shot_hint = SHOT_TYPES[scene_index % len(SHOT_TYPES)]
    scene_tone = getattr(scene, "scene_tone", "").strip().upper()
    scene_tone_line = f"\nScene tone: {scene_tone}" if scene_tone else ""

    overlay_hint = ""
    if scene_tone == "SCIENCE":
        overlay_hint = (
            "\nThis is a SCIENCE scene — include a medically accurate ghosted anatomical overlay "
            "showing the internal biology directly relevant to the voiceover. Be specific about what "
            "anatomy appears, exactly where on the body, and how it looks."
        )
    elif scene_tone == "STRUGGLE":
        overlay_hint = (
            "\nThis is a STRUGGLE scene — emphasize her expression and body language. "
            "She is feeling the symptom. The viewer should recognize themselves in her."
        )
    elif scene_tone == "WIN":
        overlay_hint = (
            "\nThis is a WIN scene — she is active and in control. "
            "Confident posture, empowered expression. Earned, not performative."
        )

    return f"""Video topic: "{topic}"
Scene {scene.number} of {total_scenes}
Suggested shot type: {shot_hint}{scene_tone_line}{overlay_hint}

Scene action: {scene.action}
Scene setting context: {scene.setting}
Scene mood: {scene.mood}
Voiceover during this scene: "{scene.voiceover}"

Write ONE complete image prompt for this scene following all mandatory rules in the exact construction order.

Respond with ONLY a JSON object — no markdown, no commentary:
{{
  "shot_type": "<one of: medium front / wide / close up / three-quarter / close-up portrait>",
  "prompt": "<the complete image prompt as a single paragraph>"
}}"""


# ── Per-scene prompt generation ───────────────────────────────────────────────

@retry_async(retries=3)
async def generate_prompt_for_scene(
    scene: Scene,
    scene_index: int,
    total_scenes: int,
    topic: str,
    session: aiohttp.ClientSession,
) -> PromptOutput:
    """Generate one image prompt for a single scene."""
    headers = {
        "Authorization": f"Bearer {KIE_AI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-5-2",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(scene, scene_index, total_scenes, topic)},
        ],
        "temperature": 0.7,
    }

    async with session.post(
        f"{KIE_AI_BASE_URL}/chat/completions",
        headers=headers,
        json=payload,
    ) as resp:
        if resp.status != 200:
            body = await resp.text()
            raise RuntimeError(
                f"Kie AI GPT-5.2 call failed for scene {scene.number} [{resp.status}]: {body}"
            )
        data = await resp.json(content_type=None)

    raw = data["choices"][0]["message"]["content"].strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)

    parsed = json.loads(raw)
    _validate_prompt(parsed, scene.number)

    prompt_text = parsed["prompt"].strip()
    shot_type   = parsed["shot_type"].strip()

    log(f"[Prompt] Scene {scene.number} [{shot_type}] — {len(prompt_text.split())} words")

    return PromptOutput(
        scene_number=scene.number,
        prompt=prompt_text,
        shot_type=shot_type,
        scene_action=scene.action,
    )


# ── Validation ────────────────────────────────────────────────────────────────

_FORBIDDEN_PHRASES = [
    "natural lighting",
    "casual clothes",
    "workout clothes",
    "neutral expression",
    "dark background",
    "beautiful background",
    "nice lighting",
    "various objects",
    "some furniture",
    "some props",
    "she looks comfortable",
    "young woman",
    "smooth skin",
    "elderly",
    "frail",
    "old woman",
    "older woman",
    "wrinkled",
    "skeleton",
    "skull fully visible",
    "transparent body",
    "translucent skin",
]

_REQUIRED_ENDING = "render style: high-end cgi, not stylized, not cartoon, not pixar, not photorealistic, real adult female proportions, editorial health campaign still."

_VALID_SHOT_TYPES = {"medium front", "wide", "close up", "three-quarter", "close-up portrait"}


def _validate_prompt(parsed: dict, scene_number: int) -> None:
    for key in ("shot_type", "prompt"):
        if key not in parsed:
            raise ValueError(f"[Prompt] Scene {scene_number} response missing key: '{key}'")

    shot = parsed["shot_type"].strip().lower()
    if shot not in _VALID_SHOT_TYPES:
        raise ValueError(
            f"[Prompt] Scene {scene_number} has invalid shot_type '{shot}'. "
            f"Must be one of: {_VALID_SHOT_TYPES}"
        )

    prompt_lower = parsed["prompt"].lower()

    for phrase in _FORBIDDEN_PHRASES:
        if phrase in prompt_lower:
            raise ValueError(
                f"[Prompt] Scene {scene_number} contains forbidden phrase: '{phrase}'"
            )

    if not prompt_lower.endswith(_REQUIRED_ENDING):
        raise ValueError(
            f"[Prompt] Scene {scene_number} does not end with the required render style closer."
        )

    if "#ff6d68" not in prompt_lower:
        raise ValueError(
            f"[Prompt] Scene {scene_number} is missing required background color #FF6D68."
        )


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_image_prompts(script: ScriptOutput) -> list[PromptOutput]:
    """
    Generate image prompts for all scenes in the script.
    Scenes are generated sequentially (same session, single connection pool)
    to maintain character and style consistency across the art director's context.

    Returns a list of PromptOutput objects in scene order.
    """
    log(f"[Prompt] Generating image prompts for {len(script.scenes)} scenes...")

    prompts: list[PromptOutput] = []

    async with aiohttp.ClientSession() as session:
        for i, scene in enumerate(script.scenes):
            result = await generate_prompt_for_scene(
                scene=scene,
                scene_index=i,
                total_scenes=len(script.scenes),
                topic=script.topic,
                session=session,
            )
            prompts.append(result)

    log(f"[Prompt] All {len(prompts)} image prompts generated.")
    for p in prompts:
        log(f"[Prompt] Scene {p.scene_number} preview: {p.prompt[:120]}...")

    return prompts
