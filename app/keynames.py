# -*- coding: utf-8 -*-
"""依欄位的中文標籤建議 key —— 模板編輯器「依標籤命名」用。

匯出欄位靠 key 跨模板對齊，所以同一個意思一定要用同一個 key（燄口功德金永遠是 yk_amt）。
手動命名時最花時間的是：記得既有表用了哪個 key、新詞要拼成什麼。這裡分兩層：

  1. 對既有欄位：把標籤和所有已登錄模板的標籤比對（正規化後完全相同、或字元相似），
     直接沿用既有 key。
  2. 組新 key：既有模板的 (key, 標籤) 本身就是一本對照表 —— 「燄口-功德金」↔ yk_amt
     教會我們 燄口→yk、功德金→amt。新標籤「梁皇寶懺-功德金」只要「梁皇寶懺」有對應，
     就組成 <片段>_amt；沒對應的詞回報為「未知詞」，請使用者命名一次（存到
     data/key_terms.json），之後每張表都沿用。

詞彙的優先順序：使用者命名（key_terms.json）> 從既有模板學到的 > 內建 SEED。
不做拼音自動轉寫：片段要人決定一次，才不會出現同一個詞兩種拼法。
"""
import json, re, threading
from collections import Counter, defaultdict
from pathlib import Path

from .config import DATA

TERMS_FILE = DATA / 'key_terms.json'
FRAG_RE = re.compile(r'^[a-z][a-z0-9]{0,23}$')
KEY_RE = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_lock = threading.Lock()
_CJK = re.compile(r'[\u3400-\u9fff]')

# 屬性詞：各表通用、意思固定。從既有模板學到的會覆蓋這裡。
SEED = {
    '功德金': 'amt', '金額': 'amt', '功德主': 'donor', '數量': 'count', '堂數': 'tang',
    '消災': 'xz', '超度': 'cd', '陽上人': 'yang', '地址': 'addr', '姓名': 'name',
    '電話': 'phone', '勾選': 'chk', '其他': 'other', '內容': 'txt',
}

# 同義異寫：比對前一律換成右邊的寫法
_VARIANTS = str.maketrans({'渡': '度', '焰': '燄', '它': '他', '台': '臺'})
_WORDS = (('連絡', '聯絡'),)
_DASH = re.compile(r'\s*[-－—–_/／|｜·・、:：]\s*|\s+')
_DROP = re.compile(r'[\s()（）\[\]【】「」『』〔〕.。,，;；!！?？*＊※]')


def norm(s):
    """標籤正規化：全形數字轉半形、異寫統一、各種分隔號統一成 '-'、去標點空白。"""
    s = (s or '').strip()
    s = ''.join(chr(ord(c) - 0xFEE0) if '０' <= c <= '９' or 'Ａ' <= c <= 'ｚ' else c for c in s)
    s = s.translate(_VARIANTS).lower()
    for a, b in _WORDS: s = s.replace(a, b)
    s = _DASH.sub('-', s)
    s = _DROP.sub('', s)
    return re.sub(r'-+', '-', s).strip('-')

def parts(label):
    return [p for p in norm(label).split('-') if p]

def _split_num(s):
    m = re.match(r'^(.*?)(\d+)$', s)
    return (m.group(1), m.group(2)) if m and m.group(1) else (s, None)


# ── 詞彙 ─────────────────────────────────────────────────────
def load_terms():
    try: d = json.loads(TERMS_FILE.read_text('utf-8'))
    except (OSError, ValueError): return {}
    return {norm(k): v for k, v in d.items() if isinstance(v, str) and FRAG_RE.match(v) and norm(k)}

def save_terms(new):
    """合併使用者命名的詞（{中文詞: 片段}）；片段空字串表示刪除。回傳整份。"""
    bad = [f'{k}→{v}' for k, v in new.items() if v and not FRAG_RE.match(v)]
    if bad: raise ValueError('片段只能用小寫英數、英文字母開頭、不含底線：' + '、'.join(bad))
    with _lock:
        cur = load_terms()
        for k, v in new.items():
            k = norm(k)
            if not k or '-' in k: raise ValueError(f'詞「{k}」不能含分隔號')
            if v: cur[k] = v
            else: cur.pop(k, None)
        TERMS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = TERMS_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1, sort_keys=True), 'utf-8'); tmp.replace(TERMS_FILE)
        return cur

def _pairs(templates, extra_rois=None):
    """(key, label, type) —— 所有已登錄模板（含已停用）＋ 草稿裡「使用者新取的」key。
       草稿裡沿用自起始模板的 key 不算：框可能已改標成別的項目（燄口的框改標梁皇），
       拿它學會教出 梁皇→yk。"""
    out, known = [], set()
    for t in templates:
        if getattr(t, 'deleted', False): continue          # 刪除的模板可能是建錯的：不學它的命名
        for k, r in t.rois.items(): out.append((k, r.get('label') or '', r.get('type'))); known.add(k)
    for k, r in (extra_rois or {}).items():
        if k not in known and not re.match(r'^field_\d+$', k): out.append((k, r.get('label') or '', r.get('type')))
    return out

def learn(pairs):
    """從 (key, 標籤) 學「中文詞 → key 片段」。標籤段數與 key 段數相同時逐段對應；
       勾選框標籤只有一段而 key 是 <x>_chk 時，學 標籤→x。結尾編號（消災功德主3 / xz_3）先拆掉。"""
    votes = defaultdict(Counter)
    for key, label, typ in pairs:
        ps, segs = parts(label), key.split('_')
        if ps:
            base, n = _split_num(ps[-1])
            if n and segs[-1] == n: ps, segs = ps[:-1] + ([base] if base else []), segs[:-1]
        if typ == 'checkbox' and len(ps) == 1 and len(segs) == 2 and segs[1] == 'chk': segs = segs[:1]
        if len(ps) != len(segs): continue
        for p, s in zip(ps, segs):
            if s and not s.isdigit() and _CJK.search(p): votes[p][s] += 1
    return {p: c.most_common(1)[0][0] for p, c in votes.items()}

def vocabulary(templates, extra_rois=None):
    """{中文詞: (片段, 來源)}；來源 user／learned／seed。"""
    v = {norm(k): (f, 'seed') for k, f in SEED.items()}
    v.update({k: (f, 'learned') for k, f in learn(_pairs(templates, extra_rois)).items()})
    v.update({k: (f, 'user') for k, f in load_terms().items()})
    return v


# ── 比對與建議 ───────────────────────────────────────────────
def _bigrams(s):
    s = s.replace('-', '')
    return Counter(s[i:i + 2] for i in range(len(s) - 1)) if len(s) > 1 else Counter([s])

def similarity(a, b):
    """正規化後標籤的相似度（字元雙連 Dice）；完全相同＝1。"""
    if a == b: return 1.0
    x, y = _bigrams(a), _bigrams(b)
    tot = sum(x.values()) + sum(y.values())
    return 2 * sum((x & y).values()) / tot if tot else 0.0

def _index(templates):
    """key → {labels: {正規化標籤: 原標籤}, types: set}（只算已登錄模板，草稿自己的 key 不算「既有」）。"""
    idx = {}
    for t in templates:
        if getattr(t, 'deleted', False): continue
        for k, r in t.rois.items():
            e = idx.setdefault(k, dict(labels={}, types=set(), pii=r.get('pii')))
            if r.get('label'): e['labels'].setdefault(norm(r['label']), r['label'])
            if r.get('type'): e['types'].add(r['type'])
    return idx

def _segment(p, vocab):
    """沒有分隔號的標籤（孝親燈陽上人）切成詞彙表裡的詞；只用 2 字以上的詞，切不完整就放棄。
       多種切法時取詞數最少的。"""
    n, best = len(p), {0: []}
    for i in range(n):
        if i not in best: continue
        for j in range(i + 2, n + 1):
            w = p[i:j]
            if w in vocab and (j not in best or len(best[i]) + 1 < len(best[j])): best[j] = best[i] + [w]
    return best.get(n) if n in best and len(best[n]) > 1 else None

def compose(label, typ, vocab):
    """依詞彙組 key。回傳 (key 或 None, 未知詞清單)。"""
    ps = parts(label)
    if not ps: return None, []
    base, n = _split_num(ps[-1])
    if n: ps = ps[:-1] + ([base] if base else [])
    frags, unknown = [], []
    for p in ps:
        if p in vocab: frags.append(vocab[p][0]); continue
        seg = _segment(p, vocab)
        if seg: frags += [vocab[w][0] for w in seg]
        else: unknown.append(p)
    if unknown: return None, unknown
    if typ == 'checkbox' and len(frags) == 1: frags.append('chk')
    if n: frags.append(n)
    key = '_'.join(frags)
    return (key if KEY_RE.match(key) else None), []

def suggest(rois, templates, terms=None, min_score=0.55, learn_from_rois=True):
    """rois: {目前 key: {label, type}}（通常是整份草稿）。terms: 這次臨時補的 {中文詞: 片段}（不存檔）。
       回傳 {目前 key: dict(label, matches=[既有欄位候選], proposed, source, unknown, confident, taken)}。
       proposed 是建議的 key；confident=True 表示可以直接套用（標籤與既有欄位完全相同且型別相符，
       或完全由詞彙組成）。"""
    idx = _index(templates)
    vocab = vocabulary(templates, rois if learn_from_rois else None)
    for k, f in (terms or {}).items():
        if f and FRAG_RE.match(f) and norm(k): vocab[norm(k)] = (f, 'user')
    out = {}
    for cur, r in rois.items():
        label, typ = r.get('label') or '', r.get('type')
        nl = norm(label)
        res = dict(label=label, matches=[], proposed=None, source=None, unknown=[], confident=False)
        if not nl: out[cur] = res; continue
        ms = []
        for k, e in idx.items():
            if not e['labels']: continue
            s, best = max((similarity(nl, l), orig) for l, orig in e['labels'].items())
            if s >= min_score:
                ms.append(dict(key=k, label=best, score=round(s, 3), types=sorted(e['types']), type_ok=typ in e['types'], pii=e['pii']))
        ms.sort(key=lambda m: (-m['score'], not m['type_ok'], m['key']))
        res['matches'] = ms[:4]
        top = ms[0] if ms else None
        if top and top['score'] == 1.0:
            res.update(proposed=top['key'], source='existing', confident=top['type_ok'])
        else:
            key, unknown = compose(label, typ, vocab)
            res['unknown'] = unknown
            if key and key in idx and nl not in idx[key]['labels']:
                # 組出來的 key 已被別的意思佔用（例如同字根不同項目）：不自動套用
                res.update(proposed=key, source='composed', confident=False)
            elif key:
                res.update(proposed=key, source='composed', confident=key not in idx or typ in idx[key]['types'])
            elif top and top['score'] >= 0.8 and top['type_ok']:
                res.update(proposed=top['key'], source='similar', confident=False)
        out[cur] = res
    # 同一個 key 被建議給多個框：全部降為不確定，讓人決定
    cnt = Counter(v['proposed'] for v in out.values() if v['proposed'])
    for v in out.values():
        v['taken'] = bool(v['proposed'] and cnt[v['proposed']] > 1)
        if v['taken']: v['confident'] = False
    return out
