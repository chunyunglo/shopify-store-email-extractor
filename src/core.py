import ipaddress
import json
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

MAX_URLS = 50
MAX_HTML = 500000
MAX_BYTES = 2000000
ROBOT_NAME = 'ShopifyEmailExtractorBot'
UA = ROBOT_NAME + '/1.0 (+https://apify.com)'
MARKERS = ('cdn.shopify.com', 'myshopify.com', 'shopify.theme', 'shopify-digital-wallet', 'shopify.shop')
ROLE = {'info', 'contact', 'hello', 'hi', 'hey', 'support', 'help', 'sales', 'team', 'service', 'customerservice',
        'customercare', 'customersupport', 'care', 'orders', 'order', 'shop', 'store', 'admin', 'office',
        'enquiries', 'enquiry', 'inquiries', 'inquiry', 'mail', 'wholesale', 'press', 'returns', 'billing',
        'cs', 'general', 'business', 'marketing'}
IMG_TLDS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'css', 'js', 'ico', 'avif'}
BAD_DOMAINS = ('sentry.io', 'wixpress.com', 'shopify.com')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')
LOCAL_CH = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-')
DOMAIN_CH = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-')
CURRENCY_RE = re.compile(r'Shopify\.currency\s*=\s*\{[^}]{0,200}?.active.\s*:\s*.([A-Za-z]{3}).')
SHOP_RE = re.compile(r'([a-z0-9][a-z0-9-]{0,62}\.myshopify\.com)', re.I)
SOCIAL = {
    'instagram': ('instagram.com',),
    'facebook': ('facebook.com', 'fb.com'),
    'tiktok': ('tiktok.com',),
    'twitter': ('twitter.com', 'x.com'),
    'youtube': ('youtube.com', 'youtu.be'),
    'pinterest': ('pinterest.com',),
    'linkedin': ('linkedin.com',),
}
SHARE = ('/sharer', '/share', '/intent', '/dialog', '/plugins')


class _FetchProblem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _blank(url):
    row = {
        'url': url, 'finalUrl': None, 'status': 'ok', 'isShopify': False, 'storeName': None,
        'description': None, 'language': None, 'currency': None, 'myshopifyDomain': None,
        'emails': [], 'primaryEmail': None, 'emailCount': 0, 'phones': [], 'primaryPhone': None,
        'contactPageUrl': None, 'ratingValue': None, 'reviewCount': None, 'error': None,
    }
    for k in SOCIAL:
        row[k] = None
    return row


def _finalize(info):
    info['emailCount'] = len(info['emails'])
    info['primaryEmail'] = info['emails'][0] if info['emails'] else None
    info['primaryPhone'] = info['phones'][0] if info['phones'] else None
    return info


def _find_emails(text):
    # linear-time scan around each '@' (a regex over arbitrary text can backtrack quadratically)
    out = []
    i = text.find('@')
    n = len(text)
    while i != -1:
        s = i
        while s > 0 and i - s < 64 and text[s - 1] in LOCAL_CH:
            s -= 1
        e = i + 1
        while e < n and e - i < 255 and text[e] in DOMAIN_CH:
            e += 1
        if s < i and e > i + 1:
            out.append(text[s:e])
        i = text.find('@', i + 1)
    return out


def _emails(soup, include_named):
    cands = []
    for a in soup.find_all('a', href=True):
        h = a['href'].strip()
        if h.lower().startswith('mailto:'):
            part = unquote(h[7:300]).split('?')[0]
            cands.extend(x.strip() for x in part.split(','))
    cands.extend(_find_emails(soup.get_text(' ')))
    out = []
    for c in cands:
        c = c.strip().strip('.').lower()
        if len(c) > 320 or not EMAIL_RE.fullmatch(c):
            continue
        local, domain = c.rsplit('@', 1)
        if domain.rsplit('.', 1)[-1] in IMG_TLDS:
            continue
        if any(domain == b or domain.endswith('.' + b) for b in BAD_DOMAINS):
            continue
        if not include_named and re.sub(r'[^a-z]', '', local) not in ROLE:
            continue
        if c not in out:
            out.append(c)
    return out


def _phones(soup):
    out = []
    for a in soup.find_all('a', href=True):
        h = a['href'].strip()
        if h.lower().startswith('tel:'):
            raw = unquote(h[4:100]).split('?')[0].strip()
            digits = re.sub(r'\D', '', raw)
            if 7 <= len(digits) <= 15:
                num = ('+' if raw.startswith('+') else '') + digits
                if num not in out:
                    out.append(num)
    return out


def _socials(soup):
    found = {k: None for k in SOCIAL}
    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if href.startswith('//'):
            href = 'https:' + href
        if not href.lower().startswith(('http://', 'https://')):
            continue
        try:
            p = urlparse(href)
            host = (p.hostname or '').lower()
        except ValueError:
            continue
        path = p.path.lower()
        if not path.strip('/') or any(path.startswith(s) for s in SHARE):
            continue
        for key, domains in SOCIAL.items():
            if found[key] is None and any(host == d or host.endswith('.' + d) for d in domains):
                found[key] = href
    return found


def _find_rating(node):
    if isinstance(node, dict):
        ar = node.get('aggregateRating')
        if isinstance(ar, dict):
            return ar
        for v in node.values():
            r = _find_rating(v)
            if r:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _find_rating(v)
            if r:
                return r
    return None


def _rating(soup):
    for s in soup.find_all('script', type='application/ld+json'):
        try:
            data = json.loads(s.string or s.get_text())
            ar = _find_rating(data)
        except (ValueError, TypeError, RecursionError):
            continue
        if ar:
            try:
                val = float(ar.get('ratingValue'))
            except (TypeError, ValueError):
                val = None
            try:
                cnt = int(float(ar.get('reviewCount') or ar.get('ratingCount')))
            except (TypeError, ValueError, OverflowError):
                cnt = None
            if val is not None or cnt is not None:
                return val, cnt
    return None, None


def _analyze(html, base_url, include_named):
    soup = BeautifulSoup(html, 'html.parser')
    low = html.lower()
    info = _blank(base_url or None)
    info.pop('url')
    info.pop('finalUrl')
    info.pop('status')
    info.pop('error')
    info['isShopify'] = any(m in low for m in MARKERS)
    og = soup.find('meta', attrs={'property': 'og:site_name'})
    if og and og.get('content', '').strip():
        info['storeName'] = og['content'].strip()
    elif soup.title and soup.title.string and soup.title.string.strip():
        info['storeName'] = soup.title.string.strip()
    md = soup.find('meta', attrs={'name': 'description'})
    if md and md.get('content', '').strip():
        info['description'] = md['content'].strip()[:300]
    tag = soup.find('html')
    if tag and tag.get('lang'):
        info['language'] = str(tag.get('lang')).strip()
    m = CURRENCY_RE.search(html)
    if m:
        info['currency'] = m.group(1).upper()
    else:
        mc = soup.find('meta', attrs={'property': 'og:price:currency'})
        if mc and mc.get('content'):
            info['currency'] = mc['content'].strip().upper()[:3]
    ms = SHOP_RE.search(html)
    if ms:
        info['myshopifyDomain'] = ms.group(1).lower()
    info['emails'] = _emails(soup, include_named)
    info['phones'] = _phones(soup)
    info.update(_socials(soup))
    info['ratingValue'], info['reviewCount'] = _rating(soup)
    try:
        base_host = urlparse(base_url or '').netloc
    except ValueError:
        base_host = ''
    for a in soup.find_all('a', href=True):
        try:
            full = urljoin(base_url or '', a['href'].strip())
            p = urlparse(full)
        except ValueError:
            continue
        if p.scheme in ('http', 'https') and 'contact' in p.path.lower() and (not base_host or p.netloc == base_host):
            info['contactPageUrl'] = full
            break
    return _finalize(info)


def _assert_public(host):
    if not host:
        raise ValueError('URL has no host name')
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        ips = [ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(host, None)]
    for ip in ips:
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError('URL points to a private or local address')


def _get(url, html_only=True):
    cur = url
    for _ in range(6):
        _assert_public(urlparse(cur).hostname or '')
        r = requests.get(cur, headers={'User-Agent': UA, 'Accept': 'text/html,text/plain;q=0.8,*/*;q=0.5',
                                       'Accept-Language': 'en'},
                         timeout=(5, 12), allow_redirects=False, stream=True)
        try:
            code = r.status_code
            loc = r.headers.get('Location')
            if code in (301, 302, 303, 307, 308) and loc:
                cur = urljoin(cur, loc)
                if not cur.lower().startswith(('http://', 'https://')):
                    raise _FetchProblem('fetch_failed', 'redirect to an unsupported URL')
                continue
            if code in (401, 403, 429):
                raise _FetchProblem('blocked', 'HTTP %d: the site refuses automated access' % code)
            if code in (404, 410):
                raise _FetchProblem('not_found', 'HTTP %d' % code)
            if code >= 400:
                raise _FetchProblem('fetch_failed', 'HTTP %d' % code)
            ctype = r.headers.get('Content-Type', '').lower()
            if html_only and ctype and 'html' not in ctype and 'xml' not in ctype:
                raise _FetchProblem('fetch_failed', 'response is not an HTML page')
            buf = b''
            for chunk in r.iter_content(65536):
                buf += chunk
                if len(buf) > MAX_BYTES:
                    break
            enc = (r.encoding or 'utf-8') if 'charset' in ctype else 'utf-8'
            try:
                text = buf.decode(enc, errors='replace')
            except LookupError:
                text = buf.decode('utf-8', errors='replace')
            return text, cur
        finally:
            r.close()
    raise _FetchProblem('fetch_failed', 'too many redirects')


def _load_robots(url):
    p = urlparse(url)
    try:
        text, _ = _get(p.scheme + '://' + p.netloc + '/robots.txt', html_only=False)
    except _FetchProblem as e:
        return False if e.status == 'blocked' else None
    rp = RobotFileParser()
    rp.parse(text.splitlines())
    return rp


def _allowed(rp, url):
    if rp is None:
        return True
    if rp is False:
        return False
    return rp.can_fetch(ROBOT_NAME, url)


def _normalize(raw):
    s = raw.strip()
    if not s or len(s) > 2000 or re.search(r'\s', s):
        return None
    if '://' not in s:
        s = 'https://' + s
    try:
        p = urlparse(s)
        host = p.hostname
    except ValueError:
        return None
    if p.scheme not in ('http', 'https') or not host or '.' not in host:
        return None
    return s


def _merge(row, extra):
    for e in extra['emails']:
        if e not in row['emails']:
            row['emails'].append(e)
    for p in extra['phones']:
        if p not in row['phones']:
            row['phones'].append(p)
    for k in SOCIAL:
        if row[k] is None and extra.get(k):
            row[k] = extra[k]
    if row['ratingValue'] is None:
        row['ratingValue'], row['reviewCount'] = extra['ratingValue'], extra['reviewCount']
    _finalize(row)


def _process_url(raw, include_named, fetch_contact):
    row = _blank(raw.strip()[:2000])
    norm = _normalize(raw)
    if norm is None:
        row.update(status='invalid_input', error='Not a valid http(s) URL or domain name')
        return row
    row['url'] = norm
    try:
        rp = _load_robots(norm)
        if not _allowed(rp, norm):
            row.update(status='robots_disallowed', error='robots.txt does not allow automated access to this page')
            return row
        text, final = _get(norm)
        row['finalUrl'] = final
        row.update(_analyze(text, final, include_named))
        if not row['isShopify']:
            row.update(status='not_shopify', error=None)
            return row
        if fetch_contact and not row['emails'] and not row['phones']:
            cur = row['contactPageUrl'] or urljoin(final, '/pages/contact')
            if urlparse(cur).netloc == urlparse(final).netloc:
                crp = rp if urlparse(cur).netloc == urlparse(norm).netloc else _load_robots(cur)
                if _allowed(crp, cur):
                    try:
                        ctext, cfinal = _get(cur)
                        _merge(row, _analyze(ctext, cfinal, include_named))
                        row['contactPageUrl'] = cfinal
                    except _FetchProblem:
                        pass
        row['status'] = 'ok'
    except ValueError as e:
        row.update(status='invalid_input', error=str(e))
    except _FetchProblem as e:
        row.update(status=e.status, error=e.message)
    except (requests.RequestException, OSError) as e:
        row.update(status='fetch_failed', error=str(e)[:200])
    return row


def run(data: dict) -> list[dict]:
    if not isinstance(data, dict):
        raise ValueError('input must be an object')
    urls = data.get('storeUrls')
    if urls is None:
        urls = []
    if not isinstance(urls, list) or not all(isinstance(u, str) for u in urls):
        raise ValueError('"storeUrls" must be a list of strings')
    if len(urls) > MAX_URLS:
        raise ValueError('"storeUrls" may contain at most %d entries' % MAX_URLS)
    html = data.get('html')
    if html is not None and not isinstance(html, str):
        raise ValueError('"html" must be a string')
    if html is not None and len(html) > MAX_HTML:
        raise ValueError('"html" is longer than %d characters' % MAX_HTML)
    page_url = data.get('pageUrl')
    if page_url is not None and not isinstance(page_url, str):
        raise ValueError('"pageUrl" must be a string')
    page_url = (page_url or '').strip()
    if page_url and not page_url.lower().startswith(('http://', 'https://')):
        raise ValueError('"pageUrl" must start with http:// or https://')
    if len(page_url) > 2000:
        raise ValueError('"pageUrl" is longer than 2000 characters')
    flags = {}
    for key, default in (('includeNamedEmails', False), ('fetchContactPage', True)):
        v = data.get(key)
        if v is None:
            v = default
        if not isinstance(v, bool):
            raise ValueError('"%s" must be true or false' % key)
        flags[key] = v
    has_html = bool(html and html.strip())
    urls = [u for u in urls if u.strip()]
    if not urls and not has_html:
        raise ValueError('provide at least one entry in "storeUrls" or some "html"')
    rows = []
    if has_html:
        row = _blank(page_url or '(html input)')
        info = _analyze(html, page_url, flags['includeNamedEmails'])
        row.update(info)
        row['status'] = 'ok' if info['isShopify'] else 'not_shopify'
        rows.append(row)
    seen = set()
    unique = []
    for u in urls:
        k = u.strip().lower()
        if k not in seen:
            seen.add(k)
            unique.append(u)
    if unique:
        with ThreadPoolExecutor(max_workers=5) as ex:
            rows.extend(ex.map(lambda u: _process_url(u, flags['includeNamedEmails'], flags['fetchContactPage']), unique))
    return rows
