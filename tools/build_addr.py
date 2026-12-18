"""
把各縣市政府的「門牌位置」資料（CSV / XLSX）轉成查詢器用的門牌驗證檔 addr/<縣市代碼>.txt

用法：
  python tools/build_addr.py <檔案>[@YYYYMM] [<檔案>[@YYYYMM] ...]

  @YYYYMM 是資料日期（可省略，例如 新北.csv@202611）。同一縣市可給多個檔案（會合併）。
  需要先有 index.html（從中取得郵局路名，用來自動辨認每個區碼屬於哪個縣市、哪個區）。

支援的欄位寫法（各縣市不同）：
  縣市：省市縣市代碼／省市縣市／縣市別代碼／CountyCode／countycode
  區　：鄉鎮市區代碼／鄉鎮市區／地址-行政區域代碼／TownCode／areacode
  路　：街路段／街、路段／街_路段／街或路段／Road／street、road、section（空白時改用「地區」）
  巷弄號：巷／弄／號（或 號樓、HouseNumber、number），或整串「地址」
輸出：gzip 壓縮 JSON 再以 base64 存成 .txt
  { v: 顯示用日期, d: YYYYMM, c: 縣市, a: { 區: { 路: { "巷|弄": "號,號:最高樓層,..." } } } }
"""
import csv, re, sys, os, json, gzip, base64, collections, io

CITY_CODE = {'臺北市':'63000','新北市':'65000','桃園市':'68000','臺中市':'66000','臺南市':'67000','高雄市':'64000',
             '基隆市':'10017','新竹市':'10018','嘉義市':'10020','新竹縣':'10004','苗栗縣':'10005','彰化縣':'10007',
             '南投縣':'10008','雲林縣':'10009','嘉義縣':'10010','屏東縣':'10013','宜蘭縣':'10002','花蓮縣':'10015',
             '臺東縣':'10014','澎湖縣':'10016','金門縣':'09020','連江縣':'09007'}
CN = {**{str(i): i for i in range(10)}, '零':0,'〇':0,'一':1,'二':2,'兩':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
def cn2num(s):
    if s.isdigit(): return int(s)
    if not re.search('[十百]', s): return int(''.join(str(CN[c]) for c in s))
    t = cur = 0
    for c in s:
        if c in CN: cur = CN[c]
        elif c == '十': t += (cur or 1) * 10; cur = 0
        elif c == '百': t += (cur or 1) * 100; cur = 0
    return t + cur
def fw(s):
    s = '' if s is None else str(s)
    return ''.join(chr(ord(c)-0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s).replace('　','').replace(' ','').strip()
def norm(s):  # 與網頁 norm() 一致：全形轉半形、台→臺、異體字、國字數字＋段巷弄
    s = fw(s).replace('ㄧ','一').replace('⼀','一').replace('台','臺').replace('舘','館').replace('峯','峰').replace('巿','市')
    return re.sub(r'([零〇一二兩三四五六七八九十百]+)(段|巷|弄)', lambda m: str(cn2num(m.group(1)))+m.group(2), s)
NUM = re.compile(r'^(臨)?(\d+)(?:之(\d+))?(?:之\d+)*號(?:之(\d+))?(?:(地下)|([零〇一二三四五六七八九十百\d]+)樓)?')
FULL = re.compile(r'^(.*?)((?:\d+(?:之\d+)?巷)?)((?:\d+(?:之\d+)?弄)?)(臨?\d+(?:之\d+)*號.*)$')

COLS = {
 'city': ['省市縣市代碼','省市縣市','縣市別代碼','縣市','countycode'],
 'area': ['鄉鎮市區代碼','鄉鎮市區','地址-行政區域代碼','towncode','areacode'],
 'road': ['街路段','街、路段','街_路段','街或路段','road','street、road、section'],
 'region': ['地區','area'],
 'lane': ['巷','lane'], 'alley': ['弄','alley'],
 'num': ['號','號樓','housenumber','number'],
 'full': ['地址'],
}
def colmap(header):
    h = [str(x or '').strip().lstrip('﻿').lower() for x in header]
    m = {}
    for k, names in COLS.items():
        for n in names:
            if n in h: m[k] = h.index(n); break
    return m

def read_rows(path):
    if path.lower().endswith('.xlsx'):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True)
        for ws in wb.worksheets:
            yield from ws.iter_rows(values_only=True)
        return
    raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', 'cp950', 'big5hkscs'):
        try: text = raw.decode(enc); break
        except UnicodeDecodeError: continue
    else: text = raw.decode('utf-8', 'replace')
    del raw
    yield from csv.reader(io.StringIO(text))

def load_post_roads(index_html):
    h = open(index_html, encoding='utf-8').read()
    b = re.search(r'id="zipdata"[^>]*>(.*?)</script>', h, re.S).group(1).strip()
    d = json.loads(gzip.decompress(base64.b64decode(b)))
    road_idx = collections.defaultdict(set)   # 路名 → {(縣市, 區)}
    for city, _, areas in d['d']:
        for area, _, roads in areas:
            for road, _, _ in roads:
                road_idx[norm(road)].add((city, area))
    return road_idx

def main(args):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    road_idx = load_post_roads(os.path.join(root, 'index.html'))
    # 各來源檔：區鍵 → 路 → 巷弄 → {號: 最高樓層}
    cities = {}
    for arg in args:
        path, _, ym = arg.partition('@')
        groups = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(dict)))
        cm = None; n = skipped = 0
        for row in read_rows(path):
            row = list(row)
            if cm is None or (row and str(row[0] or '').strip().lower() in ('省市縣市代碼','countycode','縣市別代碼','省市縣市')):
                c = colmap(row)
                if 'area' in c and ('num' in c or 'full' in c): cm = c
                continue
            g = lambda k: row[cm[k]] if k in cm and cm[k] < len(row) else ''
            n += 1
            akey = fw(g('city')) + '|' + fw(g('area'))
            if 'full' in cm:
                m = FULL.match(norm(g('full')))
                if not m: skipped += 1; continue
                road, lane, alley, numtxt = m.group(1), m.group(2), m.group(3), m.group(4)
            else:
                road = norm(g('road')) or norm(g('region'))
                lane, alley, numtxt = norm(g('lane')), norm(g('alley')), fw(g('num'))
            hm = re.match(r'^(\d+)衖(.*)$', numtxt)   # 桃園等地的「衖」（弄底下一層）
            if hm: alley, numtxt = alley + hm.group(1) + '衖', hm.group(2)
            mm = NUM.match(numtxt)
            if not road or not mm or mm.group(1): skipped += 1; continue
            sub = mm.group(3) or mm.group(4)
            num = mm.group(2) + ('-' + sub if sub else '')
            fl = 1 if mm.group(5) or not mm.group(6) else cn2num(mm.group(6))
            d = groups[akey][road][lane + '|' + alley]
            d[num] = max(d.get(num, 1), fl)
        # 用路名重疊度辨認每個區鍵屬於哪個縣市、哪個區
        assigned = 0
        for akey, roads in groups.items():
            score = collections.Counter()
            for road, lanes in roads.items():
                w = sum(len(v) for v in lanes.values())
                for ca in road_idx.get(road, ()): score[ca] += w
            total = sum(sum(len(v) for v in lanes.values()) for lanes in roads.values())
            if not score: print(f'  ！{os.path.basename(path)} 區碼 {akey}：對不到任何郵局路名，略過'); continue
            (city, area), s = score.most_common(1)[0]
            if s < total * 0.3: print(f'  ！{os.path.basename(path)} 區碼 {akey}：只有 {s*100//total}% 對得上 {city}{area}，略過'); continue
            C = cities.setdefault(city, {'a': {}, 'd': set(), 'files': set()})
            A = C['a'].setdefault(area, {})
            for road, lanes in roads.items():
                R = A.setdefault(road, {})
                for k, nums in lanes.items():
                    D = R.setdefault(k, {})
                    for x, f in nums.items(): D[x] = max(D.get(x, 1), f)
            C['d'].add(ym); C['files'].add(os.path.basename(path)); assigned += 1
        print(f'{os.path.basename(path)}：{n} 筆，略過 {skipped} 筆，{assigned}/{len(groups)} 個區對上')

    def sk(x): a, _, b = x.partition('-'); return (int(a), int(b or 0))
    os.makedirs(os.path.join(root, 'addr'), exist_ok=True)
    for city, C in cities.items():
        out = {area: {road: {k: ','.join(x + (':' + str(f) if f > 1 else '') for x, f in sorted(v.items(), key=lambda kv: sk(kv[0])))
                             for k, v in lanes.items()} for road, lanes in roads.items()} for area, roads in C['a'].items()}
        dates = sorted(x for x in C['d'] if x)
        d = dates[0] if dates and len(C['d']) == len(dates) else ''
        v = f'{int(d[:4])-1911}年{int(d[4:])}月' if d else '日期未標示'
        js = json.dumps({'v': v, 'd': d, 'c': city, 'a': out}, ensure_ascii=False, separators=(',', ':'))
        path = os.path.join(root, 'addr', CITY_CODE[city] + '.txt')
        open(path, 'w').write(base64.b64encode(gzip.compress(js.encode('utf-8'), 9)).decode())
        print(f'→ {city}：{len(out)} 區，{v}，{os.path.getsize(path)//1024} KB（{"、".join(sorted(C["files"]))}）')

if __name__ == '__main__':
    if len(sys.argv) < 2: sys.exit(__doc__)
    main(sys.argv[1:])
