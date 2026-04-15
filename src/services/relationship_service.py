"""Relationship Service — динамика отношений NPC.

Анализирует сообщения пользователя и корректирует метрики:
- trust (доверие) — 0-100
- closeness (близость) — 0-100
- tension (напряжённость) — 0-100
"""
import re
import logging

logger = logging.getLogger(__name__)

# Ключевые слова для анализа
AFFECTION_WORDS = {
    "люб", "спасибо", "благодар", "обнима", "целу", "нравишься",
    "хороший", "крутой", "умница", "молодец", "класс", "супер",
    "друг", "дружб", "доверя", "помо", "ценю", "скуча",
    "love", "thanks", "hug", "kiss", "friend", "trust", "miss",
}

CONFLICT_WORDS = {
    "ненавиж", "злю", "беси", "туп", "идиот", "дурак", "уйди",
    "отстань", "заткнись", "хватит", "предал", "обман", "врёшь",
    "плохой", "ужас", "отстой", "бред", "ерунда", "глуп",
    "hate", "stupid", "idiot", "shut", "leave", "liar", "fake",
    "betray", "useless", "garbage", "trash",
}

MEMORY_CUES = {
    "помнишь", "вспомн", "как ты сказал", "как ты говорил", "раньше ты",
    "ты обещал", "ты делал", "мы обсужд", "прошлый раз",
    "remember", "you said", "you told", "last time", "before",
}

# Пороги для эволюции (growth points)
EVOLUTION_THRESHOLDS = {
    "stabilizing": 0,      # начальный
    "adapting": 15,        # NPC начинает раскрываться
    "deepening": 35,       # NPC проявляет инициативу
    "flourishing": 60,     # NPC полноценный компаньон
}


def analyze_message(text: str) -> dict:
    """Анализировать сообщение и вернуть дельты метрик."""
    text_lower = text.lower()
    words = set(re.findall(r"[а-яёa-z]{3,}", text_lower))

    trust_delta = 0
    closeness_delta = 0
    tension_delta = 0

    affection_count = len(words & AFFECTION_WORDS)
    conflict_count = len(words & CONFLICT_WORDS)
    memory_count = len(words & MEMORY_CUES)

    # Ласковые слова → trust↑ closeness↑ tension↓
    if affection_count > 0:
        trust_delta += affection_count * 2
        closeness_delta += affection_count * 2
        tension_delta -= affection_count * 1

    # Конфликтные слова → trust↓ closeness↓ tension↑
    if conflict_count > 0:
        trust_delta -= conflict_count * 3
        closeness_delta -= conflict_count * 2
        tension_delta += conflict_count * 3

    # Упоминание прошлого → closeness↑ (NPC ценит что помнят)
    if memory_count > 0:
        closeness_delta += memory_count * 1
        trust_delta += memory_count * 1

    # Длина сообщения: длинные → больше доверия
    if len(text) > 200:
        trust_delta += 1
        closeness_delta += 1

    # Короткие/грубые → напряжение
    if len(text) < 10 and text_lower.strip() in {"да", "нет", "ок", "ага", "угу"}:
        tension_delta += 1

    return {
        "trust_delta": trust_delta,
        "closeness_delta": closeness_delta,
        "tension_delta": tension_delta,
        "affection_count": affection_count,
        "conflict_count": conflict_count,
        "memory_count": memory_count,
    }


def calculate_growth_points(relationship: dict) -> int:
    """Подсчитать очки роста для эволюции."""
    trust = relationship.get("trust", 50)
    closeness = relationship.get("closeness", 30)
    tension = relationship.get("tension", 20)
    # Высокий trust + closeness - tension = рост
    return max(0, (trust + closeness - tension) // 3)


def determine_evolution_stage(growth_points: int) -> str:
    """Определить стадию эволюции по очкам роста."""
    if growth_points >= EVOLUTION_THRESHOLDS["flourishing"]:
        return "flourishing"
    elif growth_points >= EVOLUTION_THRESHOLDS["deepening"]:
        return "deepening"
    elif growth_points >= EVOLUTION_THRESHOLDS["adapting"]:
        return "adapting"
    return "stabilizing"


def build_relationship_context(relationship: dict) -> str:
    """Создать контекст отношений для системного промпта."""
    trust = relationship.get("trust", 50)
    closeness = relationship.get("closeness", 30)
    tension = relationship.get("tension", 20)
    stage = relationship.get("evolution_stage", "stabilizing")

    stage_descriptions = {
        "stabilizing": "Ты ещё присматриваешься к собеседнику. Будь осторожен, отвечай сдержанно.",
        "adapting": "Ты начинаешь привыкать к собеседнику. Можешь быть чуть более открытым.",
        "deepening": "Ты доверяешь собеседнику. Можешь проявлять инициативу, шутить, делиться мыслями.",
        "flourishing": "Ты полностью доверяешь собеседнику. Ты — полноценный компаньон. Можешь спорить, предлагать идеи, проявлять эмоции.",
    }

    lines = [
        f"СОСТОЯНИЕ ОТНОШЕНИЙ:",
        f"  Доверие: {trust}/100",
        f"  Близость: {closeness}/100",
        f"  Напряжённость: {tension}/100",
        f"  Стадия: {stage}",
        f"  {stage_descriptions.get(stage, stage_descriptions['stabilizing'])}",
    ]

    if tension > 70:
        lines.append("  Ты чувствуешь сильное напряжение. Отвечай холодно, коротко.")
    elif closeness > 70 and trust > 70:
        lines.append("  Вы очень близки. Можешь быть тёплым, открытым, даже уязвимым.")

    return "\n".join(lines)
