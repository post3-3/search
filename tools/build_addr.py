"""
把縣市政府的「門牌位置數值資料」CSV 轉成查詢器用的門牌驗證檔 addr/<縣市代碼>.txt

用法：
  python tools/build_addr.py <門牌CSV> <資料日期，例如 2026-12-02>

CSV 需有欄位：省市縣市代碼、鄉鎮市區代碼、街路段（或 街_路段、街、路段）、地區、巷、弄、號
輸出格式：gzip 壓縮的 JSON，再以 base64 存成 .txt（所有主機都能正確提供）
{ v: 日期, c: 縣市名稱, a: { 區名: { 路名: { "巷|弄": "號,號:最高樓層,..." } } } }
"""
import csv, re, sys, os, json, gzip, base64, collections

AREA = {  # 鄉鎮市區代碼 → 名稱
 '63000010':'松山區','63000020':'信義區','63000030':'大安區','63000040':'中山區','63000050':'中正區','63000060':'大同區',
 '63000070':'萬華區','63000080':'文山區','63000090':'南港區','63000100':'內湖區','63000110':'士林區','63000120':'北投區',
 '66000010':'中區','66000020':'東區','66000030':'南區','66000040':'西區','66000050':'北區','66000060':'西屯區','66000070':'南屯區',
 '66000080':'北屯區','66000090':'豐原區','66000100':'東勢區','66000110':'大甲區','66000120':'清水區','66000130':'沙鹿區',
 '66000140':'梧棲區','66000150':'后里區','66000160':'神岡區','66000170':'潭子區','66000180':'大雅區','66000190':'新社區',
 '66000200':'石岡區','66000210':'外埔區','66000220':'大安區','66000230':'烏日區','66000240':'大肚區','66000250':'龍井區',
 '66000260':'霧峰區',
 '6600100':'中區', '6600200':'東區', '6600300':'南區', '6600400':'西區', '6600500':'北區', '6600600':'西屯區', '6600700':'南屯區', '6600800':'北屯區', '6600900':'豐原區', '6601000':'東勢區', '6601100':'大甲區', '6601200':'清水區', '6601300':'沙鹿區', '6601400':'梧棲區', '6601500':'后里區', '6601600':'神岡區', '6601700':'潭子區', '6601800':'大雅區', '6601900':'新社區', '6602000':'石岡區', '6602100':'外埔區', '6602200':'大安區', '6602300':'烏日區', '6602400':'大肚區', '6602500':'龍井區', '6602600':'霧峰區', '6602700':'太平區', '6602800':'大里區', '6602900':'和平區','66000270':'太平區','66000280':'大里區','66000290':'和平區',
}
CITY = {'63000':'臺北市','66000':'臺中市','66':'臺中市'}
CN = {**{str(i):i for i in range(10)}, '零':0,'〇':0,'一':1,'二':2,'兩':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
def cn2num(s):
    if s.isdigit(): return int(s)
    if not re.search('[十百]', s): return int(''.join(str(CN[c]) for c in s))
    t = cur = 0
    for c in s:
        if c in CN: cur = CN[c]
        elif c == '十': t += (cur or 1) * 10; cur = 0
        elif c == '百': t += (cur or 1) * 100; cur = 0
    return t + cur
def fw(s): return ''.join(chr(ord(c)-0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s).replace('　','').replace(' ','')
def norm(s):
    s = fw(s).replace('台', '臺').replace('舘', '館').replace('峯', '峰').replace('巿', '市')
    return re.sub(r'([零〇一二兩三四五六七八九十百]+)(段|巷|弄)', lambda m: str(cn2num(m.group(1)))+m.group(2), s)
NUM = re.compile(r'^(臨)?(\d+)(?:之(\d+))?(?:之\d+)?號(?:(地下)|([零〇一二三四五六七八九十百\d]+)樓)?')

def main(src, ver):
    data = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(dict)))
    city = None; skipped = 0; n = 0
    with open(src, encoding='utf-8-sig', errors='replace') as f:
        for r in csv.DictReader(f):
            n += 1
            city = city or CITY.get(r['省市縣市代碼'].strip())
            area = AREA.get(r['鄉鎮市區代碼'].strip())
            road = norm(r.get('街路段') or r.get('街_路段') or r.get('街、路段') or r.get('地區') or '')
            m = NUM.match(fw(r['號']))
            if not area or not road or not m or m.group(1): skipped += 1; continue
            key = norm(r['巷']) + '|' + norm(r['弄'])
            num = m.group(2) + ('-' + m.group(3) if m.group(3) else '')
            fl = -1 if m.group(4) else (cn2num(m.group(5)) if m.group(5) else 1)
            d = data[area][road][key]
            d[num] = max(d.get(num, 1), fl) if fl > 0 else max(d.get(num, 1), 1)
    def sk(x): a, _, b = x.partition('-'); return (int(a), int(b or 0))
    out = {}
    for area, roads in data.items():
        out[area] = {}
        for road, lanes in roads.items():
            out[area][road] = {k: ','.join(x + (':' + str(f) if f > 1 else '') for x, f in sorted(v.items(), key=lambda kv: sk(kv[0]))) for k, v in lanes.items()}
    code = {'臺北市':'63000','臺中市':'66000'}[city]
    js = json.dumps({'v': ver, 'c': city, 'a': out}, ensure_ascii=False, separators=(',', ':'))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(os.path.join(root, 'addr'), exist_ok=True)
    path = os.path.join(root, 'addr', code + '.txt')
    open(path, 'w').write(base64.b64encode(gzip.compress(js.encode('utf-8'), 9)).decode())
    print(f'{city}：{n} 筆，略過 {skipped} 筆（臨時門牌或格式不符），輸出 {path}（{os.path.getsize(path)//1024} KB）')

if __name__ == '__main__':
    if len(sys.argv) < 3: sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
