"""Ask the app every question in cases.json and score the answers.

Run from the backend folder:
    python evals/run.py --label baseline
    python evals/run.py --pipeline interpreter --label interpreter
    python evals/run.py --only retrieve-1 pattern-2
    python evals/run.py --rescore baseline    (score saved answers again after changing a case)

An answer passes when the expected numbers, places and map moves are in it (checked in code)
and it means the same as the expected answer (checked by the model).
Held-back cases are only reported as a total, so they don't influence prompt changes.
"""
import argparse
import json
import logging
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

EVALS = Path(__file__).resolve().parent
sys.path.insert(0, str(EVALS.parent))
os.chdir(EVALS.parent)

# config loads .env, so MONGO_URI has to be removed after it and before the routes connect
import config  # noqa: E402
os.environ.pop('MONGO_URI', None)
from flask import Flask  # noqa: E402
from routes import api as api_module  # noqa: E402
from routes.log_routes import logs_collection  # noqa: E402
from services.data_service import get_neighbors, get_state_names  # noqa: E402
from services.openai_client import chat_completion  # noqa: E402

assert logs_collection is None, 'Test questions would be saved to the study logs'

# Copies of the legends the maps send with each question (ChoroplethMap.js, DotDensityMap.js)
CHOROPLETHS = {
    'ppl_densit': ('Population Density', 'people per square mile',
                   [0, 108.6, 215.3, 424.3, 634.5, 1058.4, 10970.5],
                   ['pale yellow', 'light peach', 'light orange', 'orange', 'salmon', 'coral pink', 'dark pink']),
    'pct_tot_co': ('Underserved Population', '%', [0, 75, 80, 85, 90],
                   ['very light lavender', 'light lavender', 'light purple', 'medium purple', 'dark purple']),
    'pct_no_bb_': ('Lacking Broadband Access', '%', [0, 7.5, 10, 12.5, 15],
                   ['very light mint', 'light teal', 'teal', 'blue-teal', 'dark blue']),
}
FUELS = [('Gas', 'purple'), ('Electricity', 'teal'), ('Oil', 'orange')]


def build_legend(view):
    if view['dataset'] not in CHOROPLETHS:
        per_dot = '1,000' if view['showing_counties'] else '100,000'
        return {'map_type': 'dot_density', 'legends': [{
            'title': 'Heating Fuel Types', 'type': 'categorical', 'symbol': 'dot',
            'items': [{'label': fuel, 'color_name': color,
                       'meaning': f'each dot represents {per_dot} households that use {fuel.lower()} heating'}
                      for fuel, color in FUELS],
        }]}
    title, unit, breaks, colors = CHOROPLETHS[view['dataset']]
    last = len(breaks) - 1
    items = []
    for i, color in enumerate(colors):
        low = None if i == 0 else breaks[i]
        high = None if i == last else breaks[1] if i == 0 else round(breaks[i + 1] - 0.1, 1)
        items.append({'color_name': color, 'min': low, 'max': high})
    return {'map_type': 'choropleth',
            'legends': [{'title': title, 'type': 'graduated', 'unit': unit, 'items': items}]}


def build_request(case):
    """Build the same request the chat sends (Chatbot.js)."""
    view = case['view']
    states = view['state'].split(';') if view['state'] else []
    history = view.get('history', [])
    focus_type = 'county' if view['county'] else 'compare' if len(states) > 1 else 'state' if states else None
    return {
        'input': case['question'],
        'current_dataset': view['dataset'],
        'current_focus': {'type': focus_type, 'states': states, 'county': view['county'],
                          'city': None, 'highlightOnly': False},
        'previous_answer': history[-1] if history else None,
        'conversation_history': history,
        'question_id': f"eval-{case['id']}",
        'raw_county': view['county'],
        'raw_state': states[0] if states else None,
        'showing_counties': view['showing_counties'],
        'map_legend': build_legend(view),
    }


def has_number(text, expected):
    """True if the text gives the number, allowing for rounding."""
    for number, million in re.findall(r'(\d[\d,]*(?:\.\d+)?)(\s*million)?', text):
        number = number.rstrip(',').replace(',', '')
        decimals = len(number.split('.')[1]) if '.' in number else 0
        target = expected / 1e6 if million else expected
        if abs(float(number) - target) <= 0.5 * 10 ** -decimals + 1e-9:
            return True
    return False


def has_place(text, place):
    names = ['District of Columbia', 'Washington, D.C.', 'Washington, DC', 'Washington DC'] \
        if place == 'District of Columbia' else [place]
    if place == 'Virginia':
        text = re.sub(r'West Virginia', '', text, flags=re.I)
    return any(re.search(rf'\b{re.escape(name)}(?!\w)', text, re.I) for name in names)


def check_action(expected, response):
    keys = {'city': 'city_name', 'county': 'county_name', 'state': 'state'}
    types = {'city': 'focus_city', 'county': 'focus_county', 'state': 'focus'}
    if response.get('action_type') != types[expected['type']]:
        return [f"expected a move to a {expected['type']}, got {response.get('action_type') or 'an answer'}"]
    return [f"expected {key} {expected[key]}, got {response.get(field)}"
            for key, field in keys.items()
            if key in expected and str(response.get(field)).lower() != expected[key].lower()]


def check_facts(expected, text):
    problems = [f'missing number {value}' for value in expected.get('values') or [] if not has_number(text, value)]
    places = expected.get('places') or []
    missing = [place for place in places if not has_place(text, place)]
    if len(places) - len(missing) < expected.get('min_places', len(places)):
        problems.append('missing ' + ', '.join(missing))
    problems += [f'should not mention {place}' for place in expected.get('not_places') or [] if has_place(text, place)]
    return problems


def check_connected(text, size):
    """Check that the states in the answer are one connected group of the right size."""
    states = {state for state in get_state_names() if has_place(text, state)}
    if len(states) != size:
        return [f'expected {size} states, got {len(states)}']
    reached, waiting = set(), [min(states)]
    while waiting:
        state = waiting.pop()
        if state not in reached:
            reached.add(state)
            waiting += [name for name in get_neighbors(state) if name in states]
    return [] if reached == states else [f"not connected: {', '.join(sorted(states - reached))}"]


JUDGE_PROMPT = """You check answers from a map assistant used by screen reader users.
Compare the actual answer with the expected answer and decide if it is correct.

- The facts, the metric and the area covered must agree with the expected answer. Wording, order and length don't matter.
- The expected answer is sometimes a description of what a good answer does. Then check that the actual answer does it.
- Rounding differences are fine. Extra correct detail is fine.
- An answer that says it can't help is wrong unless the expected answer says so too.
- A missing unit is fine if the number is right.
- Follow the note if there is one.

Reply with JSON: {"correct": true or false, "reason": "one short sentence"}"""


def judge(case, text):
    details = {'question': case['question'], 'map_and_focus': case['view'],
               'expected_answer': case['expected']['answer'], 'note': case.get('note'), 'actual_answer': text}
    response = chat_completion(
        messages=[{'role': 'system', 'content': JUDGE_PROMPT},
                  {'role': 'user', 'content': json.dumps(details, ensure_ascii=False)}],
        temperature=0,
        max_completion_tokens=200,
        response_format={'type': 'json_object'},
    )
    verdict = json.loads(response.choices[0].message.content)
    return verdict['correct'] is True, verdict.get('reason', '')


def grade(case, answer):
    """Return the problems with an answer. Text is an answer; a dict is a map move, an error or an empty reply."""
    expected = case['expected']
    if isinstance(answer, dict) and answer.get('error'):
        return [f"error: {answer['error']}"]
    if expected['kind'] == 'map_action':
        return check_action(expected['action'], answer if isinstance(answer, dict) else {})
    if isinstance(answer, dict):
        return [f"no answer, got {answer.get('action_type') or 'an empty reply'}"]
    problems = check_facts(expected, answer)
    if expected.get('connected_states'):
        # The model gets state borders wrong, so code decides this one
        return problems + check_connected(answer, expected['connected_states'])
    correct, reason = judge(case, answer)
    return problems if correct else problems + [f'judge: {reason}']


def ask(client, case):
    start = time.perf_counter()
    reply = client.post('/api/analyze-input', json=build_request(case))
    seconds = time.perf_counter() - start
    response = reply.get_json(silent=True) or {}
    if reply.status_code != 200:
        response.setdefault('error', f'status {reply.status_code}')
    text = re.sub(r'<[^>]+>', ' ', str(response.get('result') or '')).strip()
    answer = text or {key: response[key] for key in ('action_type', 'city_name', 'county_name', 'state', 'error')
                      if key in response}
    return {'answer': answer, 'question_type': response.get('question_type'), 'seconds': round(seconds, 2)}


def score(results):
    passed = sum(r['passed'] for r in results)
    return f'{passed}/{len(results)} ({passed / len(results):.0%})' if results else 'none'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--label', help='save the results to evals/results/<label>.json')
    parser.add_argument('--pipeline', choices=['classic', 'interpreter'], help='default: QUESTION_PIPELINE in .env')
    parser.add_argument('--rescore', metavar='LABEL', help='score the answers in evals/results/<LABEL>.json again')
    parser.add_argument('--only', nargs='+', metavar='ID', help='run only these cases')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    if args.pipeline:
        config.DevelopmentConfig.QUESTION_PIPELINE = args.pipeline

    cases = json.loads((EVALS / 'cases.json').read_text())
    if args.only:
        unknown = set(args.only) - {case['id'] for case in cases}
        if unknown:
            parser.error(f"unknown case: {', '.join(sorted(unknown))}")
        cases = [case for case in cases if case['id'] in args.only]

    app = Flask(__name__)
    app.register_blueprint(api_module.api, url_prefix='/api')
    client = app.test_client()

    saved = {}
    if args.rescore:
        saved = {r['id']: r for r in json.loads((EVALS / 'results' / f'{args.rescore}.json').read_text())['results']}
        cases = [case for case in cases if case['id'] in saved]

    results = []
    for case in cases:
        reply = saved.get(case['id']) or ask(client, case)
        problems = grade(case, reply['answer'])
        result = {'id': case['id'], 'category': case['category'], 'held_out': case['held_out'],
                  'question': case['question'], 'expected': case['expected']['answer'], 'answer': reply['answer'],
                  'question_type': reply['question_type'], 'passed': not problems, 'problems': problems,
                  'seconds': reply['seconds']}
        results.append(result)
        if not case['held_out'] or args.only:
            print(f"{'pass' if result['passed'] else 'FAIL'}  {result['id']:<28} {result['seconds']:>5.1f}s  "
                  f"{'; '.join(result['problems'])}", flush=True)

    by_category = defaultdict(list)
    for result in results:
        by_category[result['category']].append(result)
    print('\nBy category')
    for category, group in by_category.items():
        print(f'  {category:<24} {score(group)}')
    seconds = [r['seconds'] for r in results]
    print(f"\nAll: {score(results)}")
    print(f"Used for tuning: {score([r for r in results if not r['held_out']])}")
    print(f"Held back: {score([r for r in results if r['held_out']])}")
    print(f'Time per question: median {statistics.median(seconds):.1f}s, longest {max(seconds):.1f}s')

    if args.label:
        path = EVALS / 'results' / f'{args.label}.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({'model': config.DevelopmentConfig.OPENAI_MODEL, 'results': results},
                                   indent=2, ensure_ascii=False) + '\n')
        print(f'Saved to {path.relative_to(EVALS.parent)}')


if __name__ == '__main__':
    main()
