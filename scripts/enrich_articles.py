# -*- coding: utf-8 -*-
"""
摘要库字段扩展：为 articles.json 每条记录补充 doi / arxiv / evidence /
workAreas / journal 五个字段（向后兼容：旧字段一律不动）。

设计原则：
- 纯函数、无网络请求，可离线对全量数据重跑（回填历史记录）；
- 提取不到就填 null / 空数组，绝不臆造；
- evidence 判定规则（按顺序，命中即停）：
    1. preprint：有 arXiv id，或域名属于预印本平台，或 DOI 前缀属于
       预印本登记机构（10.48550 arXiv、10.21203 Research Square、
       10.5194/egusphere EGUsphere、10.31223 ESSOAr 等）；
    2. journal：有 DOI（且非预印本），或域名属于已知期刊出版商；
    3. other：其余（新闻、机构动态、GitHub、博客等）。
- journal 判定：优先用日报自带 sourceName（来源署名，排除通用词）；
  其次用 DOI 后缀/前缀的无歧义映射表（只收录能一一对应的）；
  两者都没有则 null。
- workAreas：标题+摘要关键词映射到 TY 五个工作领域，可多选，
  无匹配为空数组。关键词表见 WORK_AREA_KEYWORDS，宁可漏标不可乱标：
  只用与该领域强相关的词。
"""

import re
from urllib.parse import urlparse, unquote

# ─── DOI / arXiv 提取 ────────────────────────────────────────────────

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>\[\]]+")
ARXIV_NEW_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv[:\s])(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
ARXIV_DOI_RE = re.compile(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", re.I)
ARXIV_OLD_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([a-z\-]+(?:\.[A-Z]{2})?/\d{7})", re.I)


def _clean_doi(raw):
    doi = unquote(raw).strip()
    # 去掉 URL 尾部常见的标点与残留参数
    doi = doi.split("?")[0].split("#")[0]
    doi = doi.rstrip(".,;:)]}>\"'")
    # 平衡括号：DOI 本身可含括号（如 10.1016/S... (xx)），只去掉多余的右括号
    while doi.endswith(")") and doi.count("(") < doi.count(")"):
        doi = doi[:-1]
    return doi.lower()


NATURE_PATH_RE = re.compile(r"nature\.com/articles/(s\d{5}-\d{3}-\d{5}-[a-z0-9])", re.I)


def extract_doi(url):
    """从 URL 中提取 DOI（小写），无则 None。

    Nature 系文章页 URL 本身嵌 DOI 后缀（nature.com/articles/s41467-...），
    对应 DOI 恒为 10.1038/<后缀>，属可靠推导而非臆造。
    """
    if not url:
        return None
    m = NATURE_PATH_RE.search(url)
    if m:
        return "10.1038/" + m.group(1).lower()
    m = DOI_RE.search(unquote(url))
    if not m:
        return None
    doi = _clean_doi(m.group(0))
    # 过滤明显不是 DOI 的误命中（如 10.1234/ 后只有一两位字符）
    if len(doi.split("/", 1)[1]) < 3:
        return None
    return doi


def extract_arxiv(url, doi=None):
    """从 URL 或 arXiv DOI 中提取 arXiv id，无则 None。"""
    if doi:
        m = ARXIV_DOI_RE.search(doi)
        if m:
            return m.group(1)
    if not url:
        return None
    m = ARXIV_NEW_RE.search(url)
    if m:
        return m.group(1)
    m = ARXIV_OLD_RE.search(url)
    if m:
        return m.group(1)
    return None


# ─── evidence 判定 ───────────────────────────────────────────────────

PREPRINT_DOMAINS = {
    "arxiv.org", "export.arxiv.org", "researchsquare.com",
    "biorxiv.org", "medrxiv.org", "eartharxiv.org", "ssrn.com",
    "egusphere.copernicus.org", "chemrxiv.org", "essoar.org",
    "preprints.org", "osf.io",
}
PREPRINT_DOI_PREFIXES = ("10.48550/", "10.21203/", "10.5194/egusphere-",
                         "10.31223/", "10.1101/", "10.26434/", "10.31219/",
                         "10.22541/", "10.20944/")

JOURNAL_DOMAINS = {
    "nature.com", "science.org", "sciencedirect.com", "link.springer.com",
    "springer.com", "wiley.com", "onlinelibrary.wiley.com", "agu.org",
    "agupubs.onlinelibrary.wiley.com", "frontiersin.org", "mdpi.com",
    "ieeexplore.ieee.org", "ieee.org", "tandfonline.com",
    "cambridge.org", "pnas.org", "copernicus.org", "essd.copernicus.org",
    "journals.ametsoc.org", "ametsoc.org", "academic.oup.com",
    "royalsocietypublishing.org", "plos.org", "journals.plos.org",
    "peerj.com", "karger.com", "degruyter.com", "iopscience.iop.org",
    "aip.org", "pubs.aip.org", "acs.org", "pubs.acs.org",
    "cell.com", "thelancet.com", "bmj.com", "jamanetwork.com",
}


def _domain(url):
    try:
        return urlparse(url).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def classify_evidence(url, doi, arxiv, source_name=""):
    """返回 'journal' / 'preprint' / 'other'。规则见模块 docstring。"""
    dom = _domain(url)
    path = urlparse(url).path.lower() if url else ""
    src = (source_name or "").lower()
    if arxiv or dom in PREPRINT_DOMAINS:
        return "preprint"
    # Copernicus 讨论/预印本页（如 essd.copernicus.org/preprints/）与
    # 来源署名自带“预印本/preprint”的，一律按预印本
    if "/preprints/" in path or "预印本" in src or "preprint" in src:
        return "preprint"
    if doi and doi.startswith(PREPRINT_DOI_PREFIXES):
        return "preprint"
    if doi:
        return "journal"
    if dom in JOURNAL_DOMAINS or any(dom.endswith("." + d) for d in JOURNAL_DOMAINS):
        return "journal"
    return "other"


# ─── journal 判定 ────────────────────────────────────────────────────

# sourceName 里不是期刊名的通用词（命中则不用 sourceName）
GENERIC_SOURCE_NAMES = {
    "", "新闻", "官网", "公众号", "github", "arxiv", "动态", "资讯",
    "博客", "网站", "机构", "大学", "研究所", "实验室", "公司", "平台",
    "日报", "周报", "报告", "会议", "论坛", "媒体", "报纸", "杂志社",
}

# DOI → 期刊名无歧义映射（后缀模式优先于前缀；只收录一一对应的）
DOI_SUFFIX_JOURNALS = [
    (r"^10\.1038/s41586-", "Nature"),
    (r"^10\.1038/s41467-", "Nature Communications"),
    (r"^10\.1038/s41561-", "Nature Geoscience"),
    (r"^10\.1038/s41558-", "Nature Climate Change"),
    (r"^10\.1038/s41597-", "Scientific Data"),
    (r"^10\.1038/s43247-", "Communications Earth & Environment"),
    (r"^10\.1038/s41612-", "npj Climate and Atmospheric Science"),
    (r"^10\.1126/science\.", "Science"),
    (r"^10\.1126/sciadv\.", "Science Advances"),
    (r"^10\.5194/essd-", "Earth System Science Data"),
    (r"^10\.5194/gmd-", "Geoscientific Model Development"),
    (r"^10\.5194/tc-", "The Cryosphere"),
    (r"^10\.5194/bg-", "Biogeosciences"),
    (r"^10\.5194/hess-", "Hydrology and Earth System Sciences"),
    (r"^10\.5194/os-", "Ocean Science"),
    (r"^10\.5194/amt-", "Atmospheric Measurement Techniques"),
    (r"^10\.5194/acp-", "Atmospheric Chemistry and Physics"),
    (r"^10\.5194/nhess-", "Natural Hazards and Earth System Sciences"),
    (r"^10\.1016/j\.rse\.", "Remote Sensing of Environment"),
    (r"^10\.1016/j\.ocemod\.", "Ocean Modelling"),
    (r"^10\.1016/j\.jqsrt\.", "Journal of Quantitative Spectroscopy and Radiative Transfer"),
    (r"^10\.3390/rs\d", "Remote Sensing"),
    (r"^10\.3390/jmse\d", "Journal of Marine Science and Engineering"),
    (r"^10\.3390/w\d", "Water"),
    (r"^10\.3390/atmos\d", "Atmosphere"),
    (r"^10\.3390/sensors\d", "Sensors"),
    (r"^10\.3390/ijgi\d", "ISPRS International Journal of Geo-Information"),
    (r"^10\.1109/tgrs\.", "IEEE Transactions on Geoscience and Remote Sensing"),
    (r"^10\.1109/lgrs\.", "IEEE Geoscience and Remote Sensing Letters"),
    (r"^10\.1109/jstars\.", "IEEE Journal of Selected Topics in Applied Earth Observations and Remote Sensing"),
    (r"^10\.1109/joe\.", "IEEE Journal of Oceanic Engineering"),
    (r"^10\.1017/eds\.", "Environmental Data Science"),
    (r"^10\.1073/pnas\.", "Proceedings of the National Academy of Sciences"),
    (r"^10\.5194/egusphere-", "EGUsphere (preprint)"),
]


def infer_journal(article, doi, evidence):
    """可靠得出期刊名才填，否则 None。预印本一律 None（平台名不算期刊）。"""
    if evidence == "preprint":
        return None
    src = (article.get("sourceName") or "").strip()
    if (src and src.lower() not in GENERIC_SOURCE_NAMES
            and "预印本" not in src and "preprint" not in src.lower()
            and evidence == "journal"):
        return src
    if doi:
        for pattern, name in DOI_SUFFIX_JOURNALS:
            if re.match(pattern, doi):
                return name
    return None


# ─── workAreas 映射 ──────────────────────────────────────────────────

WORK_AREA_KEYWORDS = {
    "数据重建": [
        "重建", "reconstruction", "reconstruct", "再分析", "reanalysis",
        "数据同化", "data assimilation", "assimilation", "填补", "gap-fill",
        "gap fill", "插值", "interpolat", "降尺度", "downscal",
        "超分辨率", "super-resolution", "super resolution", "反演",
        "retrieval", "格点化", "gridded", "三维重建", "3d reconstruction",
        "状态估计", "state estimation", "缺测", "inpainting",
    ],
    "质量控制": [
        "质量控制", "质控", "quality control", "异常检测",
        "anomaly detection", "偏差订正", "bias correction", "校准",
        "calibrat", "交叉验证", "cross-validation", "cross validation",
        "不确定性", "uncertainty", "误差分析", "error analysis",
        "基准测试", "benchmark", "数据清洗", "data cleaning",
        "去噪", "denois", "一致性检验", "consistency check",
    ],
    "产品制作": [
        "产品", "product", "数据集", "dataset", "data set", "业务化",
        "operational", "预报", "forecast", "预测", "prediction",
        "predict", "监测", "monitoring", "制图", "mapping",
        "业务运行", "业务系统", "服务平台", "service platform",
    ],
    "汇交审查": [
        "汇交", "审查", "submission review", "元数据", "metadata",
        "fair", "数据共享", "data sharing", "数据管理", "data management",
        "归档", "archiv", "标准", "standard", "规范", "互操作",
        "interoperab", "数据发布", "data publication", "开放数据",
        "open data", "数据目录", "catalog",
    ],
    "共享航次与地质样品": [
        "航次", "cruise", "地质", "geolog", "样品",
        "沉积", "sediment", "岩心", "core sample", "科考",
        "expedition", "调查船", "research vessel",
        "共享航次", "地质样品", "海底", "seafloor", "seabed",
    ],
}


def map_work_areas(article):
    """标题+摘要关键词映射，返回命中的工作领域列表（可多选，可为空）。"""
    text = f"{article.get('title', '')} {article.get('summary', '')}".lower()
    hits = []
    for area, keywords in WORK_AREA_KEYWORDS.items():
        if any(kw.lower() in text for kw in keywords):
            hits.append(area)
    return hits


# ─── 汇总入口 ────────────────────────────────────────────────────────

def enrich_article(article):
    """原地补充五个新字段并返回该记录。旧字段不动。"""
    url = article.get("url", "")
    doi = extract_doi(url)
    arxiv = extract_arxiv(url, doi)
    evidence = classify_evidence(url, doi, arxiv, article.get("sourceName", ""))
    article["doi"] = doi
    article["arxiv"] = arxiv
    article["evidence"] = evidence
    article["workAreas"] = map_work_areas(article)
    article["journal"] = infer_journal(article, doi, evidence)
    return article


def enrich_all(articles):
    """对全量记录补充新字段（新抓取与历史回填共用同一逻辑）。"""
    for art in articles:
        enrich_article(art)
    return articles


def enrichment_stats(articles):
    """扩展字段的覆盖统计，写入 articles.json 的 stats 供监控。"""
    by_evidence, by_area = {}, {}
    doi_n = arxiv_n = journal_n = 0
    for art in articles:
        by_evidence[art.get("evidence")] = by_evidence.get(art.get("evidence"), 0) + 1
        for area in art.get("workAreas", []):
            by_area[area] = by_area.get(area, 0) + 1
        doi_n += bool(art.get("doi"))
        arxiv_n += bool(art.get("arxiv"))
        journal_n += bool(art.get("journal"))
    return {
        "doiCount": doi_n,
        "arxivCount": arxiv_n,
        "journalCount": journal_n,
        "byEvidence": by_evidence,
        "byWorkArea": by_area,
    }


if __name__ == "__main__":
    # 独立回填模式：对现有 _data/articles.json 全量补字段后写回
    import json
    import os

    data_file = os.path.join(os.path.dirname(__file__), "..", "_data", "articles.json")
    with open(data_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    enrich_all(data["articles"])
    data.setdefault("stats", {})["enrichment"] = enrichment_stats(data["articles"])
    with open(data_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"已回填 {len(data['articles'])} 条：{data['stats']['enrichment']}")
