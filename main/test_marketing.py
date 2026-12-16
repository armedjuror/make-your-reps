import json
import re

from django.test import TestCase

from main.marketing import PAGES

PAGE_PATHS = ['/pricing', '/features/habits', '/features/fitness', '/features/squads', '/features/focus-mode',
              '/about']


class MarketingPageTests(TestCase):
    def test_every_page_renders_with_seo_basics(self):
        self.assertEqual(sorted(p['path'] for p in PAGES.values()), sorted(PAGE_PATHS))
        for path in PAGE_PATHS:
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            html = r.content.decode()
            self.assertEqual(html.count('<h1>'), 1, path)
            self.assertIn(f'<link rel="canonical" href="https://makeyourreps.com{path}">', html)
            self.assertIn('property="og:title"', html)
            blob = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
            types = {n['@type'] for n in json.loads(blob)['@graph']}
            self.assertTrue({'BreadcrumbList', 'WebPage', 'FAQPage'} <= types, path)

    def test_titles_and_descriptions_are_unique(self):
        titles = {p['title'] for p in PAGES.values()}
        descriptions = {p['description'] for p in PAGES.values()}
        self.assertEqual(len(titles), len(PAGES))
        self.assertEqual(len(descriptions), len(PAGES))
        for p in PAGES.values():
            self.assertLessEqual(len(p['description']), 200)

    def test_trailing_slash_redirects_to_canonical(self):
        for path in PAGE_PATHS:
            r = self.client.get(path + '/')
            self.assertEqual(r.status_code, 301, path)
            self.assertEqual(r['Location'], path)

    def test_pricing_has_offers_and_internal_links_resolve(self):
        html = self.client.get('/pricing').content.decode()
        self.assertIn('"@type": "Offer"', html)
        for page in PAGES.values():
            for href in re.findall(r'href="(/[^"#]*)"', json.dumps(page)):
                href = href.strip('\\')
                if href in ('/', '/discover/', '/privacy-policy', '/mcp-docs', '/release-log') or href in PAGE_PATHS:
                    continue
                self.fail(f'{page["path"]} links to unknown {href}')

    def test_sitemap_lists_each_page_once(self):
        body = self.client.get('/sitemap.xml').content.decode()
        for path in PAGE_PATHS:
            self.assertEqual(body.count(f'<loc>https://makeyourreps.com{path}</loc>'), 1, path)

    def test_robots_allows_search_bots_and_blocks_training_bots(self):
        body = self.client.get('/robots.txt').content.decode()
        groups = {}
        for block in body.strip().split('\n\n'):
            lines = block.splitlines()
            agents = [l.split(': ', 1)[1] for l in lines if l.startswith('User-agent:')]
            for a in agents:
                groups[a] = lines
        for bot in ('OAI-SearchBot', 'PerplexityBot', 'Claude-SearchBot', 'ChatGPT-User'):
            self.assertIn('Allow: /', groups[bot], bot)
            self.assertIn('Disallow: /board/', groups[bot], bot)
        for bot in ('GPTBot', 'ClaudeBot', 'Google-Extended', 'CCBot'):
            self.assertIn('Disallow: /', groups[bot], bot)
            self.assertNotIn('Allow: /', groups[bot], bot)
        self.assertIn('Sitemap: https://makeyourreps.com/sitemap.xml', body)

    def test_nav_links_to_new_pages(self):
        html = self.client.get('/about').content.decode()
        for path in ('/pricing', '/features/habits', '/features/fitness', '/features/squads',
                     '/features/focus-mode'):
            self.assertIn(f'href="{path}"', html)

    def test_titles_use_one_format_and_nav_links_are_plain(self):
        titles = []
        for path in PAGE_PATHS + ['/', '/privacy-policy', '/release-log', '/mcp-docs']:
            html = self.client.get(path).content.decode()
            title = re.search(r'<title>(.*?)</title>', html, re.S).group(1).strip()
            self.assertRegex(title, r'^[^|]+ · Make Your Reps$', path)
            titles.append(title)
            if path in PAGE_PATHS:
                nav = re.search(r'<nav class="landing-nav".*?</nav>', html, re.S).group(0)
                foot = re.search(r'<footer.*?</footer>', html, re.S).group(0)
                for part in (nav, foot):
                    for href, text in (('/pricing', 'Pricing'), ('/features/fitness', 'Fitness plans'),
                                       ('/features/habits', 'Habit tracker'), ('/features/squads', 'Squads'),
                                       ('/features/focus-mode', 'Focus mode'), ('/about', 'About')):
                        self.assertRegex(part, rf'<a href="{href}">{text}</a>')
        self.assertEqual(len(titles), len(set(titles)))
