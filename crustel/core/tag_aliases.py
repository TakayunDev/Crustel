# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Japanese search terms for common image tags. Keys remain the model's original tags."""

from functools import cache


# The first term is the display name. Further terms are alternate spellings and readings.
_WORDS = {
    "sky": "空 そら", "blue_sky": "青空 あおぞら", "cloud": "雲 くも", "clouds": "雲 くも",
    "cloudy_sky": "曇り空", "sun": "太陽 日差し", "sunlight": "日光 木漏れ日",
    "sunset": "夕焼け 夕日 夕暮れ ゆうやけ", "sunrise": "日の出 朝日", "dawn": "夜明け",
    "day": "昼 昼間", "night": "夜 よる", "night_sky": "夜空 よぞら",
    "starry_sky": "星空 ほしぞら", "star_(sky)": "星 ほし", "stars": "星 ほし",
    "moon": "月 つき", "full_moon": "満月", "crescent_moon": "三日月", "moonlight": "月明かり",
    "rain": "雨 あめ", "rainbow": "虹 にじ", "snow": "雪 ゆき", "snowing": "降雪 雪降り",
    "fog": "霧", "water": "水 みず", "ocean": "海 うみ", "sea": "海 うみ",
    "beach": "海辺 ビーチ 砂浜 海岸", "pool": "プール", "river": "川", "lake": "湖",
    "waterfall": "滝", "underwater": "水中 海中", "waves": "波", "mountain": "山",
    "forest": "森 林 もり", "tree": "木 樹木", "grass": "草 芝生", "nature": "自然",
    "flower": "花 はな", "flowers": "花 はな", "flower_field": "花畑", "rose": "薔薇 バラ ばら",
    "sunflower": "向日葵 ひまわり", "cherry_blossoms": "桜 さくら サクラ 桜の花",
    "sakura": "桜 さくら サクラ", "petals": "花びら 花弁", "petal": "花びら",
    "autumn_leaves": "紅葉 こうよう", "maple_leaf": "もみじ 楓", "leaf": "葉",
    "spring": "春", "summer": "夏", "autumn": "秋", "fall": "秋", "winter": "冬",
    "fireworks": "花火 はなび", "festival": "祭り お祭り", "lantern": "提灯 ランタン",
    "shrine": "神社", "torii": "鳥居", "new_year": "正月 新年", "christmas": "クリスマス",
    "christmas_tree": "クリスマスツリー", "santa_hat": "サンタ帽", "santa_costume": "サンタ衣装",
    "presents": "プレゼント", "halloween": "ハロウィン", "ghost": "幽霊 おばけ",
    "witch": "魔女", "witch_hat": "魔女帽子", "vampire": "吸血鬼", "spooky": "ホラー",
    "indoors": "屋内 室内", "outdoors": "屋外 外", "scenery": "風景 景色 背景",
    "city": "街 都市", "cityscape": "街並み 都市風景", "night_cityscape": "夜景",
    "street": "通り 道路", "building": "建物", "bridge": "橋", "stairs": "階段",
    "window": "窓", "room": "部屋", "bedroom": "寝室", "classroom": "教室",
    "bed": "ベッド", "pillow": "枕", "blanket": "毛布", "chair": "椅子", "table": "テーブル",
    "train": "電車 列車", "car": "車 自動車", "food": "食べ物 料理", "drink": "飲み物",
    "1girl": "女の子 女性 女の子1人", "2girls": "女の子2人", "multiple_girls": "複数の女の子",
    "1boy": "男の子 男性 男の子1人", "2boys": "男の子2人", "multiple_boys": "複数の男の子",
    "girl": "女の子 少女", "boy": "男の子 少年", "woman": "女性 女の人", "man": "男性 男の人",
    "female": "女性 雌 メス", "male": "男性 雄 オス",
    "solo": "一人 ひとり ソロ", "no_humans": "人物なし 無人", "crowd": "群衆 大人数",
    "smile": "笑顔 微笑み えがお スマイル", "grin": "にっこり 歯を見せた笑顔",
    "happy": "嬉しい 幸せ", "laughing": "笑う 笑い", "smirk": "にやり", "serious": "真顔",
    "blush": "赤面 頬染め 照れ", "crying": "泣く 泣き顔", "tears": "涙", "angry": "怒り",
    "open_mouth": "口を開ける 開口", "closed_mouth": "閉じた口", "tongue": "舌",
    "closed_eyes": "閉じた目 目閉じ 閉眼", "one_eye_closed": "片目閉じ ウィンク",
    "wink": "ウインク ウィンク", "looking_at_viewer": "カメラ目線 こちらを見る 正面",
    "looking_back": "振り向き", "from_behind": "後ろ姿 背中", "from_above": "俯瞰 上から",
    "from_below": "あおり 下から", "profile": "横顔", "portrait": "ポートレート 顔写真",
    "upper_body": "上半身", "full_body": "全身", "close-up": "アップ 接写", "selfie": "自撮り",
    "standing": "立ち 立つ", "sitting": "座り 座る", "lying": "寝転ぶ 横たわる",
    "sleeping": "睡眠 寝顔", "jumping": "ジャンプ", "hug": "ハグ 抱擁", "holding_hands": "手つなぎ",
    "v": "ピース Ｖサイン", "double_v": "ダブルピース", "heart": "ハート", "heart_hands": "手ハート",
    "hand_up": "手を上げる", "arms_up": "両手を上げる", "pawpose": "猫のポーズ",
    "hair": "髪", "eyes": "目 瞳", "long_hair": "長髪 ロングヘア 長い髪", "short_hair": "短髪 ショートヘア 短い髪",
    "very_long_hair": "超ロングヘア 超長髪", "medium_hair": "ミディアムヘア", "bangs": "前髪",
    "ponytail": "ポニーテール ポニテ", "twintails": "ツインテール ツインテ", "braid": "三つ編み",
    "hair_bun": "お団子ヘア", "ahoge": "アホ毛", "hair_ornament": "髪飾り", "hair_ribbon": "髪リボン",
    "hairclip": "ヘアピン 髪留め", "heterochromia": "オッドアイ", "glasses": "眼鏡 メガネ めがね",
    "sunglasses": "サングラス", "headphones": "ヘッドホン ヘッドフォン", "earrings": "イヤリング ピアス",
    "animal_ears": "獣耳 けもみみ ケモ耳 動物耳", "tail": "尻尾 しっぽ", "multiple_tails": "複数の尻尾",
    "horns": "角 ツノ", "wings": "翼 羽 羽根", "bat_wings": "コウモリの翼", "angel_wings": "天使の翼",
    "pointy_ears": "尖った耳 エルフ耳", "furry": "ケモノ 獣人", "kemono": "ケモノ", "anthro": "獣人",
    "black_cat": "黒猫", "cat_girl": "猫娘", "fox_girl": "狐娘", "cat_smile": "猫口", "paw_print": "肉球 足跡",
    "dress": "ドレス ワンピース", "wedding_dress": "ウェディングドレス 花嫁", "shirt": "シャツ",
    "t-shirt": "Tシャツ ティーシャツ", "skirt": "スカート", "pleated_skirt": "プリーツスカート",
    "shorts": "ショートパンツ 短パン", "pants": "ズボン パンツ", "jacket": "ジャケット",
    "coat": "コート", "hoodie": "パーカー", "hood": "フード", "sweater": "セーター ニット",
    "cardigan": "カーディガン", "blazer": "ブレザー", "suit": "スーツ", "vest": "ベスト",
    "school_uniform": "制服 学生服 学校制服", "serafuku": "セーラー服", "sailor_uniform": "セーラー服",
    "maid": "メイド メイド服", "maid_headdress": "メイドカチューシャ", "apron": "エプロン",
    "nurse": "看護師 ナース", "miko": "巫女", "japanese_clothes": "和服 和装",
    "kimono": "着物 きもの", "yukata": "浴衣 ゆかた", "furisode": "振袖", "hakama": "袴",
    "obi": "帯", "geta": "下駄", "china_dress": "チャイナドレス チャイナ服", "gothic_lolita": "ゴスロリ",
    "swimsuit": "水着 みずぎ", "bikini": "ビキニ", "school_swimsuit": "スクール水着 スク水",
    "one-piece_swimsuit": "ワンピース水着", "pajamas": "パジャマ", "long_sleeves": "長袖",
    "short_sleeves": "半袖", "sleeveless": "ノースリーブ", "hat": "帽子", "ribbon": "リボン",
    "bow": "リボン結び", "necktie": "ネクタイ", "bowtie": "蝶ネクタイ", "choker": "チョーカー",
    "gloves": "手袋", "socks": "靴下", "thighhighs": "ニーソ サイハイ", "boots": "ブーツ",
    "shoes": "靴", "sandals": "サンダル", "sneakers": "スニーカー", "mask": "マスク 仮面",
    "umbrella": "傘", "bag": "バッグ 鞄", "backpack": "リュック", "armor": "鎧 甲冑",
    "sword": "剣 刀", "gun": "銃", "weapon": "武器", "staff": "杖", "mechanical_parts": "機械パーツ",
    "music": "音楽", "stage": "ステージ 舞台", "concert": "ライブ コンサート", "microphone": "マイク",
    "singing": "歌う 歌唱", "dancing": "ダンス 踊り", "dance": "ダンス", "club": "クラブ",
    "spotlight": "スポットライト", "neon_lights": "ネオン", "glowing": "発光 光る",
    "dark": "暗い 暗闇", "backlighting": "逆光", "reflection": "反射 映り込み", "shadow": "影",
    "monochrome": "モノクロ 白黒", "simple_background": "シンプルな背景", "background": "背景",
    "blurry": "ぼかし", "blurry_background": "背景ぼけ", "depth_of_field": "被写界深度",
    "3d": "三次元 立体", "screenshot": "スクリーンショット スクショ", "virtual_youtuber": "バーチャルYouTuber",
}
_COLORS = {
    "white": "白", "black": "黒", "red": "赤", "blue": "青", "green": "緑", "yellow": "黄色",
    "purple": "紫", "pink": "ピンク", "silver": "銀", "gold": "金", "blonde": "金",
    "grey": "灰色", "gray": "灰色", "brown": "茶", "orange": "オレンジ", "aqua": "水色",
    "light_blue": "薄青", "dark_blue": "紺", "multicolored": "多色",
}
_ANIMALS = {
    "cat": ("猫", "ねこ", "ネコ"), "fox": ("狐", "きつね", "キツネ"),
    "dog": ("犬", "いぬ", "イヌ"), "wolf": ("狼", "おおかみ", "オオカミ"),
    "rabbit": ("兎", "うさぎ", "ウサギ"), "bunny": ("兎", "うさぎ", "ウサギ"),
}
# Person suffixes compose with a known head: furry_female -> ケモノ娘 / 獣人女性.
# The first form makes the display name; the rest are search aliases.
_PERSON_SUFFIXES = {
    "female": ("娘", "女性"), "girl": ("娘", "女の子"), "woman": ("女性", "女の人"),
    "male": ("男性", "男"), "boy": ("少年", "男の子"), "man": ("男性", "男の人"),
}


@cache
def japanese_terms(tag: str) -> tuple[str, ...]:
    if tag in _WORDS:
        return tuple(_WORDS[tag].split())
    if tag in _ANIMALS:
        return _ANIMALS[tag]
    prefix, _, suffix = tag.partition("_")
    if prefix in _ANIMALS and suffix in ("ears", "tail"):
        names = _ANIMALS[prefix]
        if suffix == "ears":
            return (*(name + "耳" for name in names), names[1] + "みみ", names[2] + "ミミ")
        return (names[0] + "の尻尾", names[1] + "のしっぽ")
    for key, color in _COLORS.items():
        if tag.startswith(key + "_"):
            noun = tag[len(key)+1:]
            if noun in _WORDS:
                word = _WORDS[noun].split()[0]
                forms = [color, color + "の"]
                if color in ("赤", "青", "白", "黒"):
                    forms.append(color + "い")
                if len(color) == 1:
                    forms.append(color + "色の")
                nouns = ("目", "瞳") if noun == "eyes" else (word,)
                return tuple(form + part for part in nouns for form in forms)
    head, _, suffix = tag.rpartition("_")
    if head and suffix in _PERSON_SUFFIXES:
        heads = japanese_terms(head)
        if heads:
            forms = _PERSON_SUFFIXES[suffix]
            # 魔女 or 猫娘 already say it; do not stack another 娘/女性 on the display name.
            if suffix in ("female", "girl", "woman") and heads[0].endswith(("娘", "女")):
                return tuple(dict.fromkeys((heads[0], *(name + form for name in heads for form in forms))))[:12]
            if suffix in ("male", "boy", "man") and heads[0].endswith("男"):
                return tuple(dict.fromkeys((heads[0], *(name + form for name in heads for form in forms))))[:12]
            terms = [heads[0] + forms[0]]
            terms += [name + form for name in heads[1:] for form in forms]
            terms += [heads[0] + form for form in forms[1:]]
            return tuple(dict.fromkeys(terms))[:12]
    return ()
