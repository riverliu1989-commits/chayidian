from __future__ import annotations

import re


# Offline aliases for airports whose operational name does not contain the
# municipality shown on reimbursement forms.  Longest aliases are matched
# first, so "石家庄正定" wins over "正定".
LOCATION_ALIASES = {
    "石家庄正定": "石家庄",
    "正定": "石家庄",
    "哈尔滨太平": "哈尔滨",
    "太平": "哈尔滨",
    "北京大兴": "北京",
    "大兴": "北京",
    "北京首都": "北京",
    "首都": "北京",
    "上海虹桥": "上海",
    "上海浦东": "上海",
    "虹桥": "上海",
    "浦东": "上海",
    "成都天府": "成都",
    "成都双流": "成都",
    "天府": "成都",
    "双流": "成都",
    "西安咸阳": "西安",
    "咸阳": "西安",
    "南京禄口": "南京",
    "禄口": "南京",
    "青岛胶东": "青岛",
    "胶东": "青岛",
    "广州白云": "广州",
    "白云": "广州",
    "深圳宝安": "深圳",
    "宝安": "深圳",
    "杭州萧山": "杭州",
    "萧山": "杭州",
    "天津滨海": "天津",
    "滨海": "天津",
    "重庆江北": "重庆",
    "江北": "重庆",
    "武汉天河": "武汉",
    "天河": "武汉",
    "郑州新郑": "郑州",
    "新郑": "郑州",
    "南昌昌北": "南昌",
    "昌北": "南昌",
    "厦门高崎": "厦门",
    "高崎": "厦门",
    "福州长乐": "福州",
    "长乐": "福州",
    "三亚凤凰": "三亚",
    "海口美兰": "海口",
    "长春龙嘉": "长春",
    "沈阳桃仙": "沈阳",
    "大连周水子": "大连",
    "宁波栎社": "宁波",
    "贵阳龙洞堡": "贵阳",
    "乌鲁木齐地窝堡": "乌鲁木齐",
    "西宁曹家堡": "西宁",
    "兰州中川": "兰州",
    "银川河东": "银川",
    "拉萨贡嘎": "拉萨",
    "丽江三义": "丽江",
    "西双版纳嘎洒": "西双版纳",
    "呼和浩特白塔": "呼和浩特",
}


# Major Chinese cities used as a conservative offline vocabulary.  Matching
# an explicit city name is safer than blindly deleting a final 东/西/南/北.
CITY_NAMES = {
    "北京", "上海", "天津", "重庆", "哈尔滨", "齐齐哈尔", "牡丹江", "佳木斯",
    "大庆", "绥化", "鸡西", "鹤岗", "双鸭山", "伊春", "七台河", "黑河",
    "长春", "吉林", "四平", "辽源", "通化", "白山", "松原", "白城", "延吉",
    "沈阳", "大连", "鞍山", "抚顺", "本溪", "丹东", "锦州", "营口", "阜新",
    "辽阳", "盘锦", "铁岭", "朝阳", "葫芦岛",
    "石家庄", "唐山", "秦皇岛", "邯郸", "邢台", "保定", "张家口", "承德",
    "沧州", "廊坊", "衡水", "太原", "大同", "阳泉", "长治", "晋城",
    "朔州", "晋中", "运城", "忻州", "临汾", "吕梁",
    "济南", "青岛", "淄博", "枣庄", "东营", "烟台", "潍坊", "济宁", "泰安",
    "威海", "日照", "临沂", "德州", "聊城", "滨州", "菏泽",
    "郑州", "开封", "洛阳", "平顶山", "安阳", "鹤壁", "新乡", "焦作",
    "濮阳", "许昌", "漯河", "三门峡", "南阳", "商丘", "信阳", "周口", "驻马店",
    "南京", "无锡", "徐州", "常州", "苏州", "南通", "连云港", "淮安",
    "盐城", "扬州", "镇江", "泰州", "宿迁",
    "杭州", "宁波", "温州", "嘉兴", "湖州", "绍兴", "金华", "衢州", "舟山",
    "台州", "丽水", "合肥", "芜湖", "蚌埠", "淮南", "马鞍山", "淮北",
    "铜陵", "安庆", "黄山", "滁州", "阜阳", "宿州", "六安", "亳州", "池州", "宣城",
    "福州", "厦门", "莆田", "三明", "泉州", "漳州", "南平", "龙岩", "宁德",
    "南昌", "景德镇", "萍乡", "九江", "新余", "鹰潭", "赣州", "吉安",
    "宜春", "抚州", "上饶", "武汉", "黄石", "十堰", "宜昌", "襄阳", "鄂州",
    "荆门", "孝感", "荆州", "黄冈", "咸宁", "随州",
    "长沙", "株洲", "湘潭", "衡阳", "邵阳", "岳阳", "常德", "张家界",
    "益阳", "郴州", "永州", "怀化", "娄底",
    "广州", "深圳", "珠海", "汕头", "佛山", "韶关", "湛江", "肇庆", "江门",
    "茂名", "惠州", "梅州", "汕尾", "河源", "阳江", "清远", "东莞", "中山",
    "潮州", "揭阳", "云浮", "南宁", "柳州", "桂林", "梧州", "北海", "防城港",
    "钦州", "贵港", "玉林", "百色", "贺州", "河池", "来宾", "崇左",
    "海口", "三亚", "成都", "自贡", "攀枝花", "泸州", "德阳", "绵阳",
    "广元", "遂宁", "内江", "乐山", "南充", "眉山", "宜宾", "广安",
    "达州", "雅安", "巴中", "资阳", "贵阳", "遵义", "六盘水", "安顺",
    "昆明", "曲靖", "玉溪", "保山", "昭通", "丽江", "普洱", "临沧",
    "西双版纳", "大理", "拉萨", "日喀则", "昌都", "林芝", "山南",
    "西安", "铜川", "宝鸡", "咸阳", "渭南", "延安", "汉中", "榆林",
    "安康", "商洛", "兰州", "嘉峪关", "金昌", "白银", "天水", "武威",
    "张掖", "平凉", "酒泉", "庆阳", "定西", "陇南", "西宁", "银川",
    "石嘴山", "吴忠", "固原", "中卫", "乌鲁木齐", "克拉玛依",
    "呼和浩特", "包头", "乌海", "赤峰", "通辽", "鄂尔多斯", "呼伦贝尔",
    "巴彦淖尔", "乌兰察布",
}

_TERMINAL_WORDS = re.compile(
    r"(国际机场|机场|航站楼|火车站|高铁站|铁路站|客运站|车站|站|T[1-9]\d*)",
    re.IGNORECASE,
)
_NOISE = re.compile(r"[\s·•()（）\[\]【】,，。/\\_-]+")


def canonical_city(place: object) -> str:
    """Return the city used on forms while keeping all processing offline."""
    value = str(place or "").strip()
    if not value:
        return ""
    compact = _NOISE.sub("", value)
    compact = _TERMINAL_WORDS.sub("", compact)

    for alias in sorted(LOCATION_ALIASES, key=len, reverse=True):
        if alias in compact:
            return LOCATION_ALIASES[alias]

    candidates = [city for city in CITY_NAMES if city in compact]
    if candidates:
        # "北京朝阳站" contains both the municipality "北京" and the
        # unrelated Liaoning city "朝阳".  A set-length tie is not a business
        # rule and can produce a different result between Python processes.
        # Prefer the earliest explicit city name, then the longer one.
        return min(candidates, key=lambda city: (compact.index(city), -len(city), city))

    # Safe train-station fallback for unknown places such as “某某县西站”.
    stripped = re.sub(r"(东|西|南|北)$", "", compact)
    return stripped or compact


def infer_city_from_text(text: object) -> str:
    """Find a city in a merchant/invoice description without web access."""
    value = str(text or "")
    if not value.strip():
        return ""
    for alias in sorted(LOCATION_ALIASES, key=len, reverse=True):
        if alias in value:
            return LOCATION_ALIASES[alias]
    candidates = [city for city in CITY_NAMES if city in value]
    return min(candidates, key=lambda city: (value.index(city), -len(city), city)) if candidates else ""


def city_candidates(place: object) -> tuple[str, ...]:
    """Return conservative city candidates for cross-document confirmation."""

    value = str(place or "").strip()
    if not value:
        return ()
    compact = _TERMINAL_WORDS.sub("", _NOISE.sub("", value))
    aliases = [
        target
        for alias, target in sorted(LOCATION_ALIASES.items(), key=lambda item: len(item[0]), reverse=True)
        if alias in compact
    ]
    if aliases:
        return tuple(dict.fromkeys(aliases))
    candidates = [city for city in CITY_NAMES if city in compact]
    return tuple(sorted(candidates, key=lambda city: (compact.index(city), -len(city), city)))


def resolve_city_with_evidence(
    place: object,
    supporting_cities: set[str] | None = None,
) -> tuple[str, str]:
    """Resolve a form city while retaining evidence only as an ambiguity tie-break.

    The original ticket location remains unchanged elsewhere.  Supporting
    records never override an unambiguous terminal; they only distinguish
    multiple valid city names contained in the same terminal text.
    """

    candidates = city_candidates(place)
    primary = canonical_city(place)
    if len(candidates) <= 1:
        return primary, "terminal"
    supporting = supporting_cities or set()
    corroborated = [city for city in candidates if city in supporting]
    if len(corroborated) == 1:
        return corroborated[0], "cross_document"
    return primary, "terminal_priority"


def normalize_report_locations(report: dict[str, object]) -> None:
    """Normalize recognized terminal fields while retaining the raw value."""
    location_fields = {
        "origin",
        "destination",
        "departure_station",
        "arrival_station",
    }
    for document in report.get("documents", []):
        for field in document.get("fields", []):
            if field.get("name") not in location_fields or not field.get("value"):
                continue
            raw = str(field["value"])
            normalized = canonical_city(raw)
            if normalized and normalized != raw:
                field.setdefault("raw_value", raw)
                field["value"] = normalized
