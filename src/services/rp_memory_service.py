import re

import aiohttp

from src.config import FIREWORKS_API_KEY, FIREWORKS_BASE_URL, QWEN_MODEL

RP_MEMORY_REFRESH_THRESHOLD = 8
RP_MEMORY_RECENT_LIMIT = 28


def build_rp_memory_context(active_session) -> str:
    blocks = []

    summary = (getattr(active_session, "summary", None) or "").strip()
    if summary:
        blocks.append(f"SESSION SUMMARY:\n{summary}")

    scene_state = (getattr(active_session, "scene_state", None) or "").strip()
    if scene_state:
        blocks.append(f"SCENE STATE:\n{scene_state}")

    return "\n\n".join(blocks).strip()


def should_refresh_rp_memory(active_session, message_count: int) -> bool:
    summarized_count = int(getattr(active_session, "summarized_message_count", 0) or 0)
    return message_count - summarized_count >= RP_MEMORY_REFRESH_THRESHOLD


async def generate_rp_memory_update(
    scenario: str,
    existing_summary: str,
    existing_scene_state: str,
    recent_messages: list[dict],
) -> tuple[str, str]:
    conversation = "\n".join(
        f"{'USER' if item['role'] == 'user' else 'ASSISTANT'}: {item['content']}"
        for item in recent_messages
        if item.get("content")
    )

    system_prompt = (
        "You maintain compact long-term narrative memory for a realistic roleplay session. "
        "Preserve canon, concrete facts, unresolved tensions, and the immediate dramatic direction. "
        "Do not write purple prose. Be compact, factual, and stable.\n\n"
        "Return strictly in this format:\n"
        "[SUMMARY]\n"
        "4-7 short sentences with stable canon only.\n"
        "[/SUMMARY]\n"
        "[SCENE_STATE]\n"
        "- Location: ...\n"
        "- Current situation: ...\n"
        "- Protagonist objective: ...\n"
        "- Main conflict: ...\n"
        "- Open loops: ...\n"
        "- Next pressure: ...\n"
        "[/SCENE_STATE]"
    )

    user_prompt = (
        f"RP scenario:\n{(scenario or 'No explicit scenario').strip()}\n\n"
        f"Existing summary:\n{(existing_summary or 'None').strip()}\n\n"
        f"Existing scene state:\n{(existing_scene_state or 'None').strip()}\n\n"
        f"Recent messages:\n{conversation}"
    )

    response = await _fireworks_chat(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
    )
    return _parse_memory_response(response, existing_summary, existing_scene_state)


def _parse_memory_response(response: str, fallback_summary: str, fallback_scene_state: str) -> tuple[str, str]:
    summary_match = re.search(r"\[SUMMARY\](.*?)\[/SUMMARY\]", response, flags=re.DOTALL | re.IGNORECASE)
    scene_match = re.search(r"\[SCENE_STATE\](.*?)\[/SCENE_STATE\]", response, flags=re.DOTALL | re.IGNORECASE)

    summary = summary_match.group(1).strip() if summary_match else (fallback_summary or "").strip()
    scene_state = scene_match.group(1).strip() if scene_match else (fallback_scene_state or "").strip()
    return summary[:2500], scene_state[:2500]


async def _fireworks_chat(messages: list[dict]) -> str:
    url = f"{FIREWORKS_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {FIREWORKS_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": QWEN_MODEL,
        "messages": messages,
        "max_tokens": 700,
        "temperature": 0.2,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=45)) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise Exception(f"RP memory API Error {resp.status}: {text}")
            data = await resp.json()
            return data["choices"][0]["message"]["content"].strip()
