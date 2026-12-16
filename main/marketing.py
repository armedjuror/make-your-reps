"""
Public topic pages: pricing, one page per feature, about.

Each page has its own URL, title, description, H1, canonical link and
structured data, so search engines and AI answer engines can index and cite
a page per topic. Content lives here as plain data; one template renders it.
Claims stay in step with the homepage feature list and the privacy policy.
"""
import json
import re

from django.shortcuts import render
from django.urls import path
from django.views.generic import RedirectView

from main.config_manager import get_config

SITE = 'https://makeyourreps.com'

PAGES = {
    'pricing': {
        'path': '/pricing',
        'title': 'Pricing',
        'description': 'Make Your Reps is free during early access. Pro ($2/month) and Squad ($1.20 per member per month) add room for bigger squads, public challenges and longer history.',
        'eyebrow': 'Pricing',
        'heading': 'Simple, honest pricing',
        'lead': 'Your whole board is free during early access. Paid plans add room for bigger squads and longer history, and they are coming soon.',
        'sections': [
            {'id': 'plans', 'h2': 'Plans at a glance',
             'paras': ['Habits, todos, trackers, journals, the fitness plan and focus mode are free. Paid plans only change how much room you get for squads, public challenges and history.'],
             'table': {
                 'head': ['', 'Free', 'Pro', 'Squad'],
                 'rows': [
                     ['Price', 'Free', '$2 / month', '$1.20 / month / member'],
                     ['Status', 'Available now', 'Coming soon', 'Coming soon'],
                     ['Habits, todos, trackers and journals', 'Unlimited', 'Unlimited', 'Unlimited'],
                     ['Fitness plan and workout player', 'Included', 'Included', 'Included'],
                     ['Focus mode synced across devices', 'Included', 'Included', 'Included'],
                     ['Squads and challenges', 'Included', 'More squads, more members each', 'Biggest squads, as many as you like'],
                     ['Public challenges on Discover', 'No', 'Yes', 'Unlimited'],
                     ['Squad focus sessions', 'Fewer per week', 'More every week', 'Unlimited'],
                     ['History', 'Recent history', 'A full year', 'Kept forever'],
                 ]}},
            {'id': 'free', 'h2': 'Free',
             'bullets': ['Unlimited habits, todos, trackers and journals',
                         'A fitness plan built around your goal, plus the workout player',
                         'Focus mode synced across your devices',
                         'Squads and challenges',
                         'Strava, Google Calendar and AI app (MCP) integrations']},
            {'id': 'pro', 'h2': 'Pro, $2 a month (coming soon)',
             'paras': ['For when one squad is not enough.'],
             'bullets': ['Everything in Free', 'More squads, with more members each',
                         'Public challenges listed on <a href="/discover/">Discover</a>',
                         'More squad focus sessions every week', 'A full year of history']},
            {'id': 'squad', 'h2': 'Squad, $1.20 per member a month (coming soon)',
             'paras': ['For a family, team or gym crew that wants to train together.'],
             'bullets': ['Everything in Pro, for every member', 'The biggest squads, and as many as you like',
                         'Unlimited challenges and focus sessions', 'Your full history, kept forever']},
        ],
        'faqs': [
            ('Is Make Your Reps free?', 'Yes. Everything is free during early access, including habits, todos, trackers, journals, the fitness plan, focus mode, squads and challenges.'),
            ('When will Pro and Squad be available?', 'They are coming soon. The prices above are the planned prices; there is no paid plan to buy yet.'),
            ('Will I lose my data if I stay on Free?', 'No. Plans change how much room you get for squads, public challenges and history. Your habits, todos, journals and trackers stay yours.'),
            ('Can I delete my account?', 'Yes, at any time. Deleting your account removes everything in it. See the <a href="/privacy-policy">privacy policy</a>.'),
        ],
        'related': ['features/habits', 'features/squads', 'about'],
    },

    'features/habits': {
        'path': '/features/habits',
        'title': 'Habit tracker with streaks',
        'description': 'Track habits on chosen days with checklists, streaks that survive bad days, accountability partners and PIN-locked private habits. Free on Make Your Reps.',
        'eyebrow': 'Features',
        'heading': 'A habit tracker with streaks that survive bad days',
        'lead': 'Schedule habits on the days you choose, tick them from one timeline, and keep your streak alive through travel, illness and busy weeks.',
        'sections': [
            {'id': 'schedule', 'h2': 'Schedule habits your way',
             'paras': ['Pick the days a habit is due, and add a checklist of what to do so a habit is never a vague intention. Link a habit to a routine block so it shows up at the right time of day, or pause it when life gets in the way.']},
            {'id': 'streaks', 'h2': 'Streaks that survive bad days',
             'paras': ['Most trackers reset your streak the first time you miss a day. Make Your Reps lets you mark a day as Normal, Light or Disrupted. A Light or Disrupted day asks less of you, and your streak carries on instead of breaking.'],
             'bullets': ['<strong>Normal:</strong> every habit is due.', '<strong>Light:</strong> a reduced day, for when you are short on time or energy.', '<strong>Disrupted:</strong> travel, illness or a day that fell apart.']},
            {'id': 'timeline', 'h2': 'One timeline for your day',
             'paras': ['Habits sit on the same timeline as your todos, routine blocks, meals, workouts and calendar events, in time order. Tick or skip anything right from the timeline.']},
            {'id': 'accountability', 'h2': 'Accountability partners',
             'paras': ['Invite an accountability partner who sees when you skip a habit. Doing it with someone is the simplest way to keep going, and you can take it further with <a href="/features/squads">squads</a> and challenges.']},
            {'id': 'private', 'h2': 'Private habits, trackers and journals',
             'paras': ['Lock private habits, trackers and journals behind a PIN. You can also track anything else with custom trackers (a counter, a running total or one value a day) and keep a journal for each.']},
            {'id': 'rewards', 'h2': 'XP, levels and badges',
             'paras': ['Every rep earns XP. There are eight ranks from Newcomer to Legend, and a streak bonus after seven days.']},
        ],
        'faqs': [
            ('Is the habit tracker free?', 'Yes. Habits, todos, trackers and journals are unlimited and free. See <a href="/pricing">pricing</a>.'),
            ('What happens to my streak if I miss a day?', 'Mark the day as Light or Disrupted and your streak survives. Streaks are built to cope with travel and bad days.'),
            ('Can I do a habit only on certain days?', 'Yes. Schedule each habit on the days you choose, and pause it when you need a break.'),
            ('Can someone check on me?', 'Yes. Invite an accountability partner who sees when you skip, or share habits with a squad.'),
        ],
        'related': ['features/squads', 'features/focus-mode', 'features/fitness'],
    },

    'features/fitness': {
        'path': '/features/fitness',
        'title': 'Workout plan generator',
        'description': 'Answer a few questions and get a workout plan built around your goal, equipment and injuries, with daily targets, 3D exercise demos and a workout player. Free.',
        'eyebrow': 'Features',
        'heading': 'A workout plan built around you',
        'lead': 'Answer a few questions about your goal, equipment and injuries. Make Your Reps builds the plan, sets your daily targets and walks you through each workout.',
        'sections': [
            {'id': 'plan', 'h2': 'A plan from a few questions',
             'paras': ['The setup asks about your goal, the equipment you have and any injuries, then builds a plan around your answers. Your plan lives on the same board as your habits, so a workout is just another thing on today\'s timeline.']},
            {'id': 'targets', 'h2': 'Daily targets',
             'paras': ['Your plan comes with daily targets for calories, protein, water, steps and sleep.']},
            {'id': 'exercises', 'h2': '3D exercise demos',
             'paras': ['The exercise library shows each movement as a 3D demo, so you can check your form before you start a set.']},
            {'id': 'player', 'h2': 'A workout player that counts for you',
             'paras': ['The workout player counts sets, reps and rest as you go. When you finish, you can share a poster with stickers.']},
            {'id': 'connect', 'h2': 'Strava and AI apps',
             'paras': ['Connect Strava to bring in your activity. You can also connect an AI app such as Claude through MCP to read and adjust your plan; see <a href="/mcp-docs">Connect AI apps</a>.']},
            {'id': 'together', 'h2': 'Train with other people',
             'paras': ['Run a challenge with friends, or share a board with a <a href="/features/squads">squad</a>. Use <a href="/features/focus-mode">focus mode</a> to keep a session free of distractions.']},
        ],
        'faqs': [
            ('Is the fitness plan free?', 'Yes. The fitness plan and workout player are included on the free plan.'),
            ('Does it work with injuries or limited equipment?', 'Yes. The plan is built from your goal, your equipment and any injuries you tell it about.'),
            ('Does it connect to Strava?', 'Yes. Strava, Google Calendar and AI apps through MCP are all supported.'),
            ('Is my health data private?', 'It is stored to run the app and is not sold or used for ads. See the <a href="/privacy-policy">privacy policy</a> for what is collected and how to delete it.'),
        ],
        'related': ['features/habits', 'features/focus-mode', 'features/squads'],
    },

    'features/squads': {
        'path': '/features/squads',
        'title': 'Squads: shared habit boards',
        'description': 'Squads are shared boards for friends, family or a study group, with shared habits, a squad streak, points, a weekly recap and challenges. Free to start.',
        'eyebrow': 'Features',
        'heading': 'Squads: a shared board for the people you do it with',
        'lead': 'Start a squad with friends, family or your study group. Share habits, todos and trackers, build a squad streak and keep each other going.',
        'sections': [
            {'id': 'shared-board', 'h2': 'A shared board',
             'paras': ['A squad is a board you share with other people. Add shared habits, todos and trackers, and everyone sees what the squad has done today.']},
            {'id': 'streak', 'h2': 'Squad streak, points and weekly recap',
             'paras': ['The squad builds a streak together, earns points on a leaderboard and gets a weekly recap you can share as an image.']},
            {'id': 'challenges', 'h2': 'Challenges',
             'paras': ['Run a challenge as a streak, a daily target, a ladder, or squad against squad. Share it by link, or list it publicly on <a href="/discover/">Discover</a>. Finishers get a card they can share.']},
            {'id': 'focus', 'h2': 'Focus sessions together',
             'paras': ['Schedule a focus session with your squad, with calendar invites, and join a live room at the start time. See <a href="/features/focus-mode">focus mode</a>.']},
            {'id': 'privacy', 'h2': 'What other people see',
             'paras': ['People in a squad or shared challenge see your display name and progress, never your email. Private habits, trackers and journals stay behind your PIN.']},
        ],
        'faqs': [
            ('Are squads free?', 'Yes, you can start a squad for free. Pro and Squad plans, coming soon, add more squads, bigger squads and longer history. See <a href="/pricing">pricing</a>.'),
            ('Who can I invite?', 'Anyone you share the invite link with: friends, family, a study group, a team or a gym crew.'),
            ('Do I need a squad to join a challenge?', 'No. You can join a challenge from a link or from Discover without a squad.'),
            ('Can strangers see my squad?', 'No. A squad is private to its members. Only challenges you choose to list publicly appear on Discover.'),
        ],
        'related': ['features/habits', 'features/focus-mode', 'pricing'],
    },

    'features/focus-mode': {
        'path': '/features/focus-mode',
        'title': 'Focus mode: a focus timer synced across devices',
        'description': 'A full-screen focus timer that syncs across your devices, counts toward your score and streak, and lets you focus together with a squad. Free.',
        'eyebrow': 'Features',
        'heading': 'Focus mode: a focus timer that follows you',
        'lead': 'Start a full-screen focus session on your laptop and finish it on your phone. Every session counts toward your score and your streak.',
        'sections': [
            {'id': 'timer', 'h2': 'A full-screen timer',
             'paras': ['Focus mode takes over the screen so there is only the task and the clock. Shrink it to the footer when you need the rest of your board.']},
            {'id': 'sync', 'h2': 'Synced across devices',
             'paras': ['Your timer is the same everywhere you are signed in. Start on the laptop, finish on the phone.']},
            {'id': 'score', 'h2': 'Counts toward your score and streak',
             'paras': ['Every focus session adds to your score and your streak, next to your habits, so deep work gets the same credit as everything else you do.']},
            {'id': 'together', 'h2': 'Focus together',
             'paras': ['Schedule a focus session with a <a href="/features/squads">squad</a>, send calendar invites and meet in a live room at the start time.']},
            {'id': 'together-with-habits', 'h2': 'Part of one board',
             'paras': ['Focus sits next to your <a href="/features/habits">habits</a>, todos and workouts, so you can plan a focus block like any other item on your day.']},
        ],
        'faqs': [
            ('Is focus mode free?', 'Yes. Focus mode, synced across your devices, is included on the free plan. Squad focus sessions per week are limited on the free plan; see <a href="/pricing">pricing</a>.'),
            ('Does the timer work on my phone and laptop at once?', 'Yes. It is synced across your devices, so you can start on one and finish on another.'),
            ('Do focus sessions count toward my streak?', 'Yes. Every session counts toward your score and streak.'),
            ('Can I focus with friends?', 'Yes. Schedule a focus session with your squad and join the live room together.'),
        ],
        'related': ['features/habits', 'features/squads', 'features/fitness'],
    },

    'about': {
        'path': '/about',
        'title': 'About',
        'description': 'Make Your Reps is a personal board for habits, todos, journals and fitness, built and run by Ajwad Juman in Bengaluru, India.',
        'eyebrow': 'About',
        'heading': 'About Make Your Reps',
        'lead': 'A personal board for the things you do every day, and the people who do them with you.',
        'sections': [
            {'id': 'what', 'h2': 'What it is',
             'paras': ['Make Your Reps puts habits, todos, journals, trackers, workouts and focus sessions on one timeline. It adds squads and challenges so you can do them with other people, and a fitness plan built around your goal, equipment and injuries.']},
            {'id': 'why', 'h2': 'Why it exists',
             'paras': ['Make Your Reps is built so the whole day lives in one place, and so a streak survives travel and bad days.']},
            {'id': 'who', 'h2': 'Who runs it',
             'paras': ['Make Your Reps is built and run by Ajwad Juman, a software engineer in Bengaluru, India. He uses it every day.']},
            {'id': 'open', 'h2': 'Open source',
             'paras': ['The code is public on <a href="https://github.com/armedjuror/make-your-reps" rel="noopener">GitHub</a>.']},
            {'id': 'contact', 'h2': 'Contact',
             'paras': ['Write to <a href="mailto:hello@makeyourreps.com">hello@makeyourreps.com</a>. For how data is handled, read the <a href="/privacy-policy">privacy policy</a>. For what is new, see the <a href="/release-log">release log</a>.']},
        ],
        'faqs': [
            ('Who makes Make Your Reps?', 'Ajwad Juman, a software engineer based in Bengaluru, India.'),
            ('Is it free?', 'Yes, during early access. See <a href="/pricing">pricing</a>.'),
            ('Can I connect it to an AI app?', 'Yes. It has an MCP server, so AI apps such as Claude can read and update your board when you allow it. See <a href="/mcp-docs">Connect AI apps</a>.'),
        ],
        'related': ['pricing', 'features/habits', 'features/fitness'],
    },
}

# Pages in sitemap order
SITEMAP_PATHS = [(p['path'], '0.8' if key.startswith('features/') or key == 'pricing' else '0.5')
                 for key, p in PAGES.items()]


def _strip_tags(text):
    return re.sub(r'<[^>]+>', '', text)


def _jsonld(page):
    url = SITE + page['path']
    graph = [{
        '@type': 'BreadcrumbList',
        'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': 'Make Your Reps', 'item': SITE + '/'},
            {'@type': 'ListItem', 'position': 2, 'name': page['title'], 'item': url},
        ],
    }, {
        '@type': 'WebPage', 'url': url, 'name': page['title'], 'description': page['description'],
        'isPartOf': {'@type': 'WebSite', 'name': 'Make Your Reps', 'url': SITE + '/'},
    }]
    if page.get('faqs'):
        graph.append({
            '@type': 'FAQPage',
            'mainEntity': [{'@type': 'Question', 'name': q,
                            'acceptedAnswer': {'@type': 'Answer', 'text': _strip_tags(a)}}
                           for q, a in page['faqs']],
        })
    if page['path'] == '/pricing':
        graph.append({
            '@type': 'SoftwareApplication', 'name': 'Make Your Reps', 'url': SITE + '/',
            'applicationCategory': 'ProductivityApplication', 'operatingSystem': 'Web',
            'offers': [
                {'@type': 'Offer', 'name': 'Free', 'price': '0', 'priceCurrency': 'USD'},
            ],
        })
    # Escape "</" so structured data can never close its own script tag
    return json.dumps({'@context': 'https://schema.org', '@graph': graph}).replace('</', '<\\/')


def _view(key):
    page = PAGES[key]

    def view(request):
        context = get_config().get_all()
        context.update({
            'page': page,
            'canonical': SITE + page['path'],
            'jsonld': _jsonld(page),
            'related': [PAGES[k] for k in page.get('related', []) if k in PAGES],
        })
        return render(request, 'board/marketing_page.html', context=context)

    view.__name__ = 'page_' + key.replace('/', '_').replace('-', '_')
    return view


urlpatterns = []
for _key, _page in PAGES.items():
    _route = _page['path'].lstrip('/')
    urlpatterns.append(path(_route, _view(_key), name='page-' + _key.replace('/', '-')))
    # The trailing-slash form redirects to the one canonical URL
    urlpatterns.append(path(_route + '/', RedirectView.as_view(url=_page['path'], permanent=True, query_string=True)))
