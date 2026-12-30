import logging

import openai
from config import DevelopmentConfig

logger = logging.getLogger(__name__)

FULL_DESCRIPTION_TOKEN = 'FULL_DESCRIPTION'

SYMBOL_SUFFIX = {
    'dot': ' dots',
    'outline': ' outline',
    'shading': '',
}


def _format_number(value, unit):
    text = f"{value:,.1f}"
    if text.endswith('.0'):
        text = text[:-2]
    return f"{text}%" if unit == '%' else text


def _describe_graduated(legend):
    items = legend['items']
    unit = legend.get('unit', '')
    sentences = [
        f"The {legend['title']} legend uses {len(items)} colors, from {items[0]['color_name']} "
        f"for the lowest values to {items[-1]['color_name']} for the highest, so darker colors mean higher values."
    ]
    if unit and unit != '%':
        sentences.append(f"Values are in {unit}.")
    for item in items:
        if item.get('min') is None:
            value_range = f"less than {_format_number(item['max'], unit)}"
        elif item.get('max') is None:
            value_range = f"more than {_format_number(item['min'], unit)}"
        else:
            value_range = f"{_format_number(item['min'], unit)} to {_format_number(item['max'], unit)}"
        sentences.append(f"{item['color_name'].capitalize()}: {value_range}.")
    return ' '.join(sentences)


def _describe_categorical(legend):
    items = legend['items']
    suffix = SYMBOL_SUFFIX.get(legend.get('symbol'), '')
    sentences = [f"The {legend['title']} legend has {len(items)} entries."]
    for item in items:
        sentence = f"{item['color_name'].capitalize()}{suffix}: {item['label']}"
        if item.get('meaning'):
            sentence += f", {item['meaning']}"
        sentences.append(sentence + '.')
    if legend.get('note'):
        sentences.append(legend['note'])
    return ' '.join(sentences)


def describe_legend(map_legend):
    """Build a plain-text description of every legend currently shown on the map.
    Returns None if the frontend did not send a usable legend."""
    if not isinstance(map_legend, dict) or not map_legend.get('legends'):
        return None
    try:
        descriptions = [
            _describe_graduated(legend) if legend.get('type') == 'graduated' else _describe_categorical(legend)
            for legend in map_legend['legends']
            if legend.get('items')
        ]
    except (KeyError, TypeError) as e:
        logger.error("Malformed map legend %s: %s", map_legend, e)
        return None
    if not descriptions:
        return None
    if len(descriptions) > 1:
        descriptions.insert(0, f"The map currently shows {len(descriptions)} legends.")
    return ' '.join(descriptions)


def answer_legend_question(question, map_legend):
    """Answer a question about the map legend.
    General questions get the full templated description so numbers are read exactly;
    specific questions are answered by GPT grounded only in that description."""
    description = describe_legend(map_legend)
    if not description:
        return "I don't have the legend details for this map right now. Please try again after the map finishes loading."

    system_prompt = f"""You answer questions about the legend of the map a screen-reader user is exploring.

    Legend facts:
    {description}

    Rules:
    - If the user wants a general overview of the legend (for example "Can you tell me more about the legend?", "What does the legend show?", "Explain the legend"), reply with exactly {FULL_DESCRIPTION_TOKEN} and nothing else.
    - Otherwise answer only from the legend facts, in plain text, in under 50 words. Copy numbers exactly as written in the facts.
    - If the legend facts do not answer the question, say that the legend does not show that information.
    """

    try:
        openai.api_key = DevelopmentConfig.OPENAI_API_KEY
        response = openai.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": question}
            ],
            temperature=0,
            max_tokens=150
        )
        answer = response.choices[0].message.content.strip()
    except Exception as e:
        logger.error("Error answering legend question: %s", e)
        return description

    if not answer or FULL_DESCRIPTION_TOKEN in answer:
        return description
    return answer
