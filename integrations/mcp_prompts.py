"""MCP prompts: the five skills ship with the server, so one install gives tools and skills.
Every prompt ends in a proposal the user approves; none changes data without an explicit yes."""

APPROVAL = ('Before changing anything: call propose_changes, show the user the returned summary word for word, and '
            'ask "Shall I apply this?". Call apply_proposal only after an explicit yes in this conversation. '
            'If validation fails, fix the changes and propose again. Tell the user they can undo for 7 days in '
            'Settings → Integrations → AI changes.')

PROMPTS = {
    'curate_fitness_plan': {
        'title': 'Curate my fitness plan',
        'description': 'Refine the rule-engine fitness plan around your preferences (moves you dislike, preferred days).',
        'arguments': [{'name': 'preferences', 'description': 'Anything you already know you want changed', 'required': False}],
        'text': ('Help me refine my Make Your Reps fitness plan.\n\n'
                 '1. Call get_fitness_profile and get_plan. Summarise my goal, targets, equipment, health flags and the '
                 'week as it stands, in a few lines.\n'
                 '2. Ask me about preferences: moves I dislike or find awkward, days that suit me better, how long '
                 'sessions should be, anything that hurts. {preferences}\n'
                 '3. For swaps, use get_exercises with my equipment and setting, avoiding my health flags; prefer the '
                 'same movement pattern so the plan stays balanced.\n'
                 '4. Express changes as plan.swap_exercise, plan.move_day or plan.set_dose. Never invent targets: the '
                 'server computes them.\n\n' + APPROVAL),
    },
    'weekly_checkin': {
        'title': 'Weekly fitness check-in',
        'description': 'Review the last week and step up, hold or back off.',
        'arguments': [],
        'text': ('Run my weekly fitness check-in.\n\n'
                 '1. Call get_logs and get_insights for the last 7 days, and get_plan.\n'
                 '2. Report: workouts done vs planned, sets done, PRs, walk/steps, water and protein adherence, weight '
                 'and waist trend.\n'
                 '3. Decide per exercise using the progression rules: step up when every set hit the top of the rep '
                 'range with reps to spare, back off when the bottom of the range was missed on 2+ sets two sessions '
                 'running, otherwise hold. If fewer than half the workouts happened, suggest repeating the week '
                 '(plan.repeat_phase) rather than progressing.\n'
                 '4. Food: if weight moved more than 1% a week in the wrong direction for the goal, say so plainly; '
                 'targets themselves are only changed in the app.\n\n' + APPROVAL),
    },
    'analyse_habits': {
        'title': 'Analyse my habits',
        'description': 'Find habits with low completion and suggest smaller versions or better slots.',
        'arguments': [{'name': 'days', 'description': 'How many days to look back (default 28)', 'required': False}],
        'text': ('Analyse my Make Your Reps habits over the last {days} days.\n\n'
                 '1. Call list_habits and get_insights (from = today minus {days} days).\n'
                 '2. List habits below 60% completion with their worst weekdays. For each, suggest one fix: a '
                 'smaller version ("two-minute" rule), a better day or reminder time, fewer days a week, or pausing it.\n'
                 '3. Point out what is working too, briefly.\n'
                 '4. Express fixes as habit.update / habit.pause changes.\n\n' + APPROVAL),
    },
    'routine_tuneup': {
        'title': 'Tune up my routine',
        'description': 'Compare planned timeline blocks with what actually happened and suggest moves.',
        'arguments': [],
        'text': ('Tune up my daily routine.\n\n'
                 '1. Call list_routines, get_insights and get_logs for the last 14 days.\n'
                 '2. For each routine block, compare done / skipped / dropped / missed. Find blocks that are often '
                 'missed or that clash with real activity times (focus sessions, workouts).\n'
                 '3. Suggest moves, resizes, removals or new blocks, keeping essential blocks fixed.\n'
                 '4. Express them as routine.move_block / routine.resize_block / routine.add_block / '
                 'routine.remove_block changes.\n\n' + APPROVAL),
    },
    'focus_review': {
        'title': 'Review my focus',
        'description': 'Focus minutes, interruptions and best hours; suggest a focus schedule.',
        'arguments': [],
        'text': ('Review my focus sessions.\n\n'
                 '1. Call get_insights and get_logs for the last 28 days.\n'
                 '2. Report total focus minutes, sessions, interruptions per session and my best hours '
                 '(minutes by start hour).\n'
                 '3. Suggest a weekly focus schedule around my best hours and current routine (list_routines).\n'
                 '4. If I want it on my timeline, propose routine.add_block or routine.move_block changes.\n\n'
                 + APPROVAL),
    },
}


def prompt_list():
    return [{'name': k, 'title': v['title'], 'description': v['description'], 'arguments': v['arguments']}
            for k, v in PROMPTS.items()]


def get_prompt(name, arguments):
    p = PROMPTS[name]
    args = arguments or {}
    prefs = args.get('preferences')
    text = p['text'].format(preferences=f'I already know: {prefs}' if prefs else '',
                            days=str(args.get('days') or 28))
    return {'description': p['description'],
            'messages': [{'role': 'user', 'content': {'type': 'text', 'text': text}}]}
