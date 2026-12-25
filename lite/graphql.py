import json
import re
from urllib.parse import parse_qs, unquote, urlsplit

INTERNAL_HOSTS = ('facebook.com', 'fb.com', 'fbcdn.net', 'instagram.com', 'messenger.com')
REDIRECT_KEYS = ('u', 'url', 'target', 'redirect_uri', 'next')
AD_ID_KEYS = ('ad_archive_id', 'adArchiveID', 'archive_id')
DIRECT_URL_KEYS = ('link_url', 'cta_link', 'website_url', 'destination_url', 'external_url', 'url', 'uri')
TEXT_URL_KEYS = ('text', 'body', 'title', 'caption', 'link_description', 'message')
SKIP_MEDIA_KEYS = frozenset({
    'original_image_url', 'resized_image_url', 'watermarked_resized_image_url',
    'video_hd_url', 'video_sd_url', 'video_preview_image_url',
    'watermarked_video_hd_url', 'watermarked_video_sd_url',
    'page_profile_picture_url', 'profile_picture_url', 'page_profile_uri',
    'images', 'videos', 'image_crops', 'extra_images', 'extra_videos',
    'brazil_tax_id', 'byline', 'disclaimer_label',
})
URL_IN_TEXT_RE = re.compile(r'https?://[^\s"\'<>\\]+', re.I)


def clean_destination_url(raw):
    """Unwrap Facebook redirect links and filter out internal Meta domains."""
    if not raw or not isinstance(raw, str):
        return ''
    raw = raw.strip().replace('\\/', '/')
    try:
        u = urlsplit(raw)
        host = (u.hostname or '').lower()
        if (host == 'facebook.com' or host.endswith('.facebook.com')) and re.search(r'/(l\.php|flx/warn)', u.path):
            params = parse_qs(u.query)
            target = next((params[k][0] for k in REDIRECT_KEYS if params.get(k) and params[k][0]), '')
            if not target:
                return ''
            u = urlsplit(unquote(target).strip())
            host = (u.hostname or '').lower()
        if u.scheme not in ('http', 'https') or not host or u.username or u.password:
            return ''
        if any(host == h or host.endswith('.' + h) for h in INTERNAL_HOSTS):
            return ''
        return u.geturl()
    except ValueError:
        return ''


def _collect_urls_from_ad(node, urls, depth=0):
    if depth > 12:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if k in SKIP_MEDIA_KEYS or v is None:
                continue
            if isinstance(v, str):
                if k in DIRECT_URL_KEYS:
                    cleaned = clean_destination_url(v)
                    if cleaned:
                        urls.add(cleaned)
                elif k in TEXT_URL_KEYS or 'l.php' in v or 'http://' in v or 'https://' in v:
                    for match in URL_IN_TEXT_RE.findall(v):
                        cleaned = clean_destination_url(match.rstrip('),.;'))
                        if cleaned:
                            urls.add(cleaned)
            elif isinstance(v, (dict, list)):
                _collect_urls_from_ad(v, urls, depth + 1)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                _collect_urls_from_ad(item, urls, depth + 1)
            elif isinstance(item, str) and ('http://' in item or 'https://' in item):
                for match in URL_IN_TEXT_RE.findall(item):
                    cleaned = clean_destination_url(match.rstrip('),.;'))
                    if cleaned:
                        urls.add(cleaned)


def _walk_graphql(node, rows, seen_pairs, ad_ids, depth=0):
    if depth > 28:
        return
    if isinstance(node, dict):
        ad_id = None
        for k in AD_ID_KEYS:
            val = node.get(k)
            if val is not None:
                s = str(val).strip()
                if s.isdigit() and 6 <= len(s) <= 20:
                    ad_id = s
                    break
        if ad_id:
            ad_ids.add(ad_id)
            is_active = node.get('is_active')
            active_status = str(node.get('active_status') or '').upper()
            if is_active is True or active_status == 'ACTIVE':
                status = 'active'
            elif is_active is False or active_status == 'INACTIVE':
                status = 'inactive'
            else:
                status = 'unknown'
            urls = set()
            _collect_urls_from_ad(node, urls)
            for url in urls:
                pair = (ad_id, url)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    rows.append({'adId': ad_id, 'destinationUrl': url, 'adStatus': status})
        for k, v in node.items():
            if k not in SKIP_MEDIA_KEYS and isinstance(v, (dict, list)):
                _walk_graphql(v, rows, seen_pairs, ad_ids, depth + 1)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                _walk_graphql(item, rows, seen_pairs, ad_ids, depth + 1)


def extract_graphql_rows(payload_text):
    """Parse Meta GraphQL / async JSON response (single JSON or NDJSON) into (rows, ad_ids)."""
    if not payload_text or not isinstance(payload_text, str):
        return [], set()
    text = payload_text.strip()
    if text.startswith('for (;;);'):
        text = text[9:].strip()
    if not text:
        return [], set()

    rows = []
    seen_pairs = set()
    ad_ids = set()

    for line in text.splitlines():
        chunk = line.strip()
        if not chunk:
            continue
        if chunk.startswith('for (;;);'):
            chunk = chunk[9:].strip()
        if not (chunk.startswith('{') or chunk.startswith('[')):
            continue
        try:
            data = json.loads(chunk)
        except ValueError:
            continue
        _walk_graphql(data, rows, seen_pairs, ad_ids)

    # Fallback if payload was pretty-printed multi-line JSON
    if not ad_ids and '\n' in text and (text.startswith('{') or text.startswith('[')):
        try:
            data = json.loads(text)
            _walk_graphql(data, rows, seen_pairs, ad_ids)
        except ValueError:
            pass

    return rows, ad_ids
