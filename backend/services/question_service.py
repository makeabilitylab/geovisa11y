"""Answer a question from its interpretation (interpreter.py).

Which places an answer covers is decided here, not by the model:
- A single value with no place named uses the focused place.
- Averages, rankings and extremes with no place named cover all states.
- Questions about counties use the named state, or else the focused one, or else every county.
- Patterns and outliers use the counties of the focused state only while counties are showing.
"""
from services import data_service as data
from services.analyst_service import analyze
from services.interpreter import METRICS, interpret
from services.legend_service import answer_legend_question, describe_legend
from services.openai_client import chat_completion

FUEL_DATASETS = ('gas', 'electricit', 'electricity', 'oil', 'pct_gas', 'pct_electr', 'pct_oil')
DEFAULT_RANK_LENGTH = 5
ALL_COUNTIES = 'all counties'

METRIC_MEANINGS = {
    'underserved_percent': 'On this map, "underserved" is the percentage of people in at least one group covered by the '
                           'Digital Equity Act: people with low incomes, people aged 60 or older, incarcerated people, '
                           'veterans, people with disabilities, people with a language barrier, racial or ethnic '
                           'minorities, and rural residents. It does not measure who lacks internet access.',
    'population_density': 'On this map, population density is the number of people per square mile.',
}

KNOWLEDGE_PROMPT = """You answer questions about US geography, demographics and maps for a screen reader user.
- Use plain sentences without Markdown, in under 70 words.
- Facts from the map are given below. If they have values for the places in the question, start with those values, copied exactly. Leave out facts that are not relevant.
- When asked whether two things are related, explain the general relationship from what you know, even if the map only has one of them.
- When asked for the shape of a place or what it looks like, describe the outline of its borders: the overall shape, which sides are straight, and which follow a river or coast.
- When asked what a metric means, give its full definition from the facts, including every group it lists.
- When asked why, always give the likely reasons from what you know about the area. The facts only show what is true, not why. Don't point out that the map doesn't explain it.
- When asked about a color or dots on the map, first say what they stand for.
- When you name a county, also name its state.
- Never give a number for something the map does not have. The map only has values for states and counties.

Facts from the map:
{facts}"""


class NeedsClarification(Exception):
    """The question can't be answered as asked. The message says why, or asks for what is missing."""


def reply(text, question_type, **fields):
    return {'result': text, 'question_type': question_type, **fields}


def check_state(name):
    """Return the state's name as written in the database."""
    for state in data.get_state_names():
        if state.lower() == name.strip().lower():
            return state
    raise NeedsClarification(f"This map covers the 48 connected states and Washington, D.C., so it doesn't include {name}.")


def check_county_data(state):
    if not data.get_state_names()[state]:
        raise NeedsClarification(f"This map doesn't have county data for {state}.")


class Request:
    """An interpretation with its places checked against the database."""

    def __init__(self, interpretation, view):
        self.view = view
        self.intent = interpretation['intent']
        self.level = interpretation['level']
        self.points_to_focus = interpretation['points_to_focus']
        self.is_highest = interpretation['direction'] != 'lowest'
        self.limit = interpretation['limit']
        self.condition = interpretation['condition']
        self.subject = interpretation['subject']
        self.question = interpretation['standalone_question']
        self.sql = None  # set when the data analyst answers
        self.metrics = list(dict.fromkeys(interpretation['metrics']))
        self.cities = [place for place in interpretation['places'] if place['type'] == 'city']

        self.states, self.counties = [], []
        for place in interpretation['places']:
            if place['type'] == 'state':
                self.states.append(check_state(place['name']))
            elif place['type'] == 'county':
                state = check_state(place['state']) if place['state'] else None
                county, message = data.find_county(place['name'], state, self.focused_state)
                if not county:
                    raise NeedsClarification(message)
                self.counties.append(county)

    @property
    def focused_state(self):
        return self.view['states'][0] if self.view['states'] else None

    def add_focus(self):
        """Use the focused place as if the question had named it."""
        if self.view['county'] and self.focused_state and self.level != 'state':
            self.counties.append({'county': self.view['county'], 'state': self.focused_state})
        else:
            self.states += [state for state in self.view['states'] if state not in self.states]

    def county_scope(self):
        """The state whose counties a list or ranking covers, ALL_COUNTIES, or None when it covers all states."""
        named = self.states or (self.view['states'] if self.points_to_focus else [])
        if self.level == 'state' or (self.level is None and not named):
            return None
        named = named or self.view['states']
        if not named and self.intent in ('extremum', 'rank'):
            return ALL_COUNTIES
        if len(named) != 1:
            raise NeedsClarification('Which state\'s counties do you mean?')
        check_county_data(named[0])
        return named[0]

    def pattern_scope(self):
        """The state whose counties a pattern covers, or None when it covers all states."""
        if self.level == 'state' and not self.states:
            return None
        if self.states or self.level == 'county':
            state = self.states[0] if self.states else self.focused_state
            if not state:
                raise NeedsClarification('Which state\'s counties do you mean?')
        else:
            state = self.focused_state if self.view['showing_counties'] or self.view['county'] else None
        if state:
            check_county_data(state)
        return state


def column(metric, county=False):
    return METRICS[metric][1 if county else 0]


def value_sentence(metric, state, county=None):
    found = data.retrieve_value(county or state, column(metric, bool(county)), is_county=bool(county), state=state)
    return found['result'] if found else None


def join(parts):
    return ' '.join(part for part in parts if part)


def answer_navigate(request):
    if request.cities:
        city = request.cities[0]
        if city['longitude'] is None or city['latitude'] is None or not city['state']:
            raise NeedsClarification(f"I couldn't find {city['name']}. Which state is it in?")
        return {'is_action': True, 'action_type': 'focus_city', 'city_name': city['name'],
                'state': check_state(city['state']), 'coordinates': [city['longitude'], city['latitude']]}
    if request.counties:
        county = request.counties[0]
        return {'is_action': True, 'action_type': 'focus_county', 'county_name': county['county'], 'state': county['state']}
    if request.states:
        return {'is_action': True, 'action_type': 'focus', 'state': request.states[0]}
    raise NeedsClarification('Which state, county or city do you want to go to?')


def answer_retrieve(request):
    if request.cities:
        return answer_knowledge(request)
    if not request.states and not request.counties:
        request.add_focus()
    if not request.states and not request.counties:
        raise NeedsClarification('Which state or county do you mean?')

    sentences = [value_sentence(metric, county['state'], county['county'])
                 for county in request.counties for metric in request.metrics]
    sentences += [value_sentence(metric, state) for state in request.states for metric in request.metrics]
    if len(request.counties) + len(request.states) > 1:
        return reply(join(sentences), 'compare', states=request.states) if not request.counties else \
            reply(join(sentences), 'others')
    if request.counties:
        return reply(join(sentences), 'retrieve', **request.counties[0])
    return reply(join(sentences), 'retrieve', state=request.states[0])


def answer_compare(request):
    if request.points_to_focus or len(request.states) + len(request.counties) < 2:
        request.add_focus()
    if len(request.states) + len(request.counties) < 2:
        raise NeedsClarification('Which places do you want to compare?')
    if request.counties:
        return answer_retrieve(request)
    results = [data.compare_states(request.states, column(metric)) for metric in request.metrics]
    return reply(join(results), 'compare', states=request.states)


def one_state(request):
    if not request.states:
        request.states = request.view['states'][:1]
    if not request.states:
        raise NeedsClarification('Which state do you mean?')
    return request.states[0]


def answer_compare_neighbors(request):
    state = one_state(request)
    results = [data.compare_with_neighbors(state, column(metric))['result'] for metric in request.metrics]
    return reply(join(results), 'compare_neighbors', state=state)


def answer_list_neighbors(request):
    if not request.states and not request.counties:
        request.add_focus()
    county = request.counties[0] if request.counties else None
    state = county['state'] if county else one_state(request)
    names = data.get_neighbors(state, county and county['county'])
    if not names:
        raise NeedsClarification(f"I couldn't find the neighbors of {county['county'] if county else state}.")
    listing = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    if county:
        return reply(f"Counties next to {county['county']} County, {state} include {listing}.", 'others')
    return reply(f"{state} borders {listing}.", 'others')


def answer_extremum(request):
    state = request.county_scope()
    is_county = state is not None
    state = None if state == ALL_COUNTIES else state
    results = [data.get_extrema(request.question, column(metric, is_county), state, request.is_highest, is_county)
               for metric in request.metrics]
    text = join(result['result'] for result in results)
    if len({(result['state'], result['county']) for result in results}) > 1:
        return reply(text, 'others')
    return reply(text, 'find_extremum', state=results[0]['state'], county=results[0]['county'])


def answer_rank(request):
    state = request.county_scope()
    all_counties = state == ALL_COUNTIES
    lists = [data.rank_places(column(metric, bool(state)), None if all_counties else state, request.is_highest,
                              request.limit or DEFAULT_RANK_LENGTH, all_counties)
             for metric in request.metrics]
    return reply('\n'.join(lists), 'sort')


def answer_filter(request):
    if not request.condition:
        return answer_rank(request)
    if len(request.metrics) != 1 or request.condition['value'] is None or request.condition['compared_with']:
        return answer_other_calculation(request)
    if request.level == 'county' and not request.states and not request.view['states']:
        return answer_other_calculation(request)
    state = request.county_scope()
    return reply(data.filter_places(column(request.metrics[0], bool(state)), request.condition['operator'],
                                    request.condition['value'], state), 'filter')


def answer_average(request):
    if request.level == 'county':
        return answer_other_calculation(request)
    # A state's own value is its average: density is its total population divided by its total area
    if request.states or request.counties or request.points_to_focus:
        return answer_retrieve(request)
    return reply(join(data.get_mean(column(metric)) for metric in request.metrics), 'aggregate')


def answer_range(request):
    if request.level == 'county' or request.states:
        return answer_other_calculation(request)
    return reply(join(data.get_data_range(column(metric)) for metric in request.metrics), 'data_ranges')


def answer_similar(request):
    if request.level == 'county' or request.counties:
        return answer_other_calculation(request)
    state = one_state(request)
    results = [data.find_similar(state, column(metric))['result'] for metric in request.metrics]
    return reply(join(results), 'cluster', state=state)


def pattern_column(request, state):
    metric = request.metrics[0]
    # The density map highlights density clusters, so describe those when asked about "high populations"
    if metric == 'population' and request.view['dataset'] == 'ppl_densit':
        metric = 'population_density'
    return column(metric, bool(state))


def answer_connected_group(request):
    if request.level == 'county' or not request.limit or len(request.metrics) != 1:
        return answer_other_calculation(request)
    start = request.states[0] if request.states else None
    return reply(data.connected_states(column(request.metrics[0]), request.limit, request.is_highest, start), 'analysis')


def answer_pattern(request):
    state = request.pattern_scope()
    dataset = pattern_column(request, state)
    # All fuels share one description, which handle_get_pattern gives for 'gas'
    result = data.handle_get_pattern('gas' if dataset in FUEL_DATASETS else dataset, request.question, None, state, bool(state))
    result.pop('dataset', None)
    return result


def answer_outliers(request):
    state = request.pattern_scope()
    dataset = pattern_column(request, state)
    clusters = data.get_lisa_clusters(dataset, state)
    return reply(data.find_outliers(clusters, dataset, 'counties' if state else 'states'), 'find_outliers')


def answer_urban_rural(request):
    state = one_state(request)
    check_county_data(state)
    return reply(data.compare_urban_rural_heating_fuels(state), 'urban_rural_comparison', state=state)


def answer_legend(request):
    return reply(answer_legend_question(request.question, request.view['legend']), 'describe_legend')


def answer_knowledge(request):
    facts = [METRIC_MEANINGS.get(metric) for metric in request.metrics]
    for metric in request.metrics:
        facts += [value_sentence(metric, state) for state in request.states[:4]]
        facts += [value_sentence(metric, county['state'], county['county']) for county in request.counties[:4]]
    if request.metrics:
        facts.append(describe_legend(request.view['legend']))
    response = chat_completion(
        messages=[
            {'role': 'system', 'content': KNOWLEDGE_PROMPT.format(facts='\n'.join(f'- {fact}' for fact in facts if fact))},
            {'role': 'user', 'content': request.question},
        ],
        temperature=0,
        max_completion_tokens=200,
    )
    return reply(response.choices[0].message.content.strip(), 'others')


def available_data(view):
    if view['dataset'] in FUEL_DATASETS:
        return 'home heating with gas, electricity and oil, and population'
    return 'population, population density, underserved population, broadband access and home heating fuel'


def answer_missing_data(request):
    return reply(f"This map doesn't have data on {request.subject or 'that'}. "
                 f"It has {available_data(request.view)}, by state and county.", 'others')


def answer_unsupported_action(request):
    return reply("I can't change how the map looks or make new maps. I can move the map to a place, and answer questions "
                 f"about {available_data(request.view)}, by state and county.", 'others')


def answer_other_calculation(request):
    analysis = analyze(request.question)
    request.sql = analysis['sql']
    if analysis['answer']:
        return reply(analysis['answer'], 'analysis')
    if analysis['missing']:
        request.subject = analysis['missing']
        return answer_missing_data(request)
    return reply("I couldn't work that out from the map's data. I can look up and compare places, "
                 'find the highest and lowest, and describe patterns.', 'others')


HANDLERS = {
    'navigate': answer_navigate,
    'retrieve': answer_retrieve,
    'compare': answer_compare,
    'compare_neighbors': answer_compare_neighbors,
    'list_neighbors': answer_list_neighbors,
    'extremum': answer_extremum,
    'rank': answer_rank,
    'average': answer_average,
    'range': answer_range,
    'filter': answer_filter,
    'similar': answer_similar,
    'connected_group': answer_connected_group,
    'pattern': answer_pattern,
    'outliers': answer_outliers,
    'urban_rural': answer_urban_rural,
    'legend': answer_legend,
    'knowledge': answer_knowledge,
    'missing_data': answer_missing_data,
    'unsupported_action': answer_unsupported_action,
    'other_calculation': answer_other_calculation,
}
NEEDS_METRIC = {'retrieve', 'compare', 'compare_neighbors', 'extremum', 'rank', 'average', 'range', 'filter', 'similar', 'connected_group',
                'pattern', 'outliers'}


def answer(question, view):
    """Return the response for the chat, and the interpretation for the logs."""
    view = {**view, 'states': [state for state in view['states'] if state], 'history': view['history'] or []}
    interpretation = interpret(question, view)
    try:
        request = Request(interpretation, view)
        if request.intent in NEEDS_METRIC and not request.metrics:
            request.metrics = [next((name for name, columns in METRICS.items() if columns[0] == view['dataset']),
                                    'gas_households')]
        response = HANDLERS[request.intent](request)
        interpretation['sql'] = request.sql
        if not response.get('is_action') and not response.get('result'):
            raise NeedsClarification("I couldn't find an answer to that. Could you ask it another way?")
    except NeedsClarification as problem:
        response = reply(str(problem), 'clarification_needed')
    if response.get('result'):
        response['dataset'] = view['dataset']
    return response, interpretation
