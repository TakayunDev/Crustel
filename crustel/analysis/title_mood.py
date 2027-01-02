# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0
"""Suggest local image themes from a user-confirmed title, without music analysis."""
import re
import unicodedata
from difflib import SequenceMatcher

# Title vocabulary -> visually useful concepts. Match English whole words and CJK substrings.
MOODS = (
    ("night midnight nocturne 夜 真夜中 深夜 宵 夜晚 밤", "night night_sky stars moon dark city_lights 夜空 夜景 星 月"),
    ("star stars starlight galaxy cosmic 星 星空 星屑 銀河 宇宙", "star stars starry_sky galaxy space sky moon 星 星空 宇宙"),
    ("moon lunar moonlight 月 月明かり 月光 달", "moon moonlight night night_sky 月 夜空"),
    ("rain rainy storm thunder 雨 雨音 梅雨 雷 비", "rain rainy umbrella cloud storm wet water 泣き顔 雨 傘 雲"),
    ("snow winter frost ice 雪 冬 氷 冬夜 눈 겨울", "snow winter ice snowflake white cold 雪 冬 氷 白"),
    ("spring blossom cherry sakura 春 桜 花見 樱花 봄", "spring cherry_blossoms flower petals pink tree 桜 花 春 ピンク"),
    ("summer beach ocean sea wave 夏 海 波 碧 여름 바다", "summer beach ocean sea water sky swimsuit palm_tree blue 夏 海 水着 青空"),
    ("sun sunrise sunset dawn daylight daylight 太陽 朝日 夕日 夕焼け 朝焼け 햇살", "sun sunrise sunset sky sunlight clouds golden_hour 太陽 夕焼け 空"),
    ("autumn fall leaves 紅葉 秋 가을", "autumn autumn_leaves maple_leaf leaves tree orange 秋 紅葉 木"),
    ("dream dreams dreamy fantasy magic wonder 夢 幻想 魔法 梦 꿈", "fantasy magic sparkles clouds stars flower glowing magical_girl 幻想 魔法 星 キラキラ"),
    ("love heart romance valentine 恋 愛 好き ハート 사랑", "heart smile pink flower hug couple blush ハート 笑顔 花 ピンク"),
    ("sad lonely alone goodbye tears sorrow blue sad 哀 別れ 涙 孤独 寂し 슬픔", "lonely solo tears sad rain night monochrome blue 泣き顔 夜 雨 一人"),
    ("dance disco rave party beat club neon 踊 ダンス パーティー ネオン", "dancing dance stage nightclub neon concert colorful lights ライブ ネオン 舞台"),
    ("happy joy smile sunshine 笑顔 幸せ ハッピー 즐거운", "smile laughing happy open_mouth sunlight sunny group 笑顔 晴れ 集合写真"),
    ("cute kawaii sweet candy sugar maid かわいい 可愛い 甘い メイド", "cute maid candy sweets pink bow heart smile かわいい メイド ピンク"),
    ("forest woods leaf green garden nature 森 木 緑 庭 自然 숲", "forest tree leaves flower grass nature green 森 木 花 緑"),
    ("city urban street town metropolis 東京 都会 街 都市", "city cityscape street building skyline neon road 街 建物 夜景"),
    ("road travel journey train trip adventure 旅 道 電車 旅行 冒険", "road train railway landscape mountain scenery sky 道 風景 山 空"),
    ("flower flowers bloom rose 花 薔薇 バラ 꽃", "flower rose petals garden floral flowers 花 薔薇 庭"),
    ("fire flame burning red 炎 火 赤 불", "fire flame glowing red orange sparks 炎 赤 火"),
)
STOP = set("a an the of and or to in on at for with from is it my your our you me feat featuring remix mix version live edit official song music".split())


def normalized(value):
    return unicodedata.normalize("NFKC", str(value)).casefold().replace("_", " ")


def contains(text, word):
    word = normalized(word)
    if not word:
        return False
    if word.isascii():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text))
    return word in text


def title_terms(title):
    title = normalized(title)
    direct = {w for w in re.findall(r"[a-z][a-z0-9'-]+|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", title) if w not in STOP}
    related = set()
    for cues, tags in MOODS:
        if any(contains(title, cue) for cue in cues.split()):
            related.update(normalized(tag) for tag in tags.split())
    return direct, related


def rank_photos(title, photos, index, aliases, info, *, with_quality=False):
    """Score existing photo tags/world labels; never inspect audio or request external data."""
    title = normalized(title)
    direct, related = title_terms(title)
    weights = {}
    def weight(tag):
        if tag not in weights:
            values = [normalized(tag), *(normalized(a) for a in aliases(tag))]
            score = 0
            for value in values:
                if any(contains(value, word) for word in direct) or (len(value) >= 2 and contains(title, value)):
                    score = max(score, 3)
                if any(value == word or (" " in word and contains(value, word)) for word in related):
                    score = max(score, 1)
            weights[tag] = score
        return weights[tag]
    result = []
    for photo in photos:
        scores = index.get(photo.absolute(), {})
        matches = []
        for tag, confidence in scores.items():
            w = weight(tag)
            if w:
                try:
                    confidence = min(1., max(0., float(confidence)))
                except (ValueError, TypeError):
                    confidence = 1.
                if confidence > 0:
                    matches.append(w * confidence)
        world = info.get(photo, (None, "", ""))[2]
        context = normalized(world or "")
        if context and any(contains(context, word) for word in direct):
            matches.append(2.)
        if matches:
            # Prefer a few strong associations rather than large numbers of generic tags.
            matches.sort(reverse=True)
            result.append((sum(matches[:4]), photo))
    result.sort(key=lambda value: value[0], reverse=True)
    if result:
        paths = [photo for _, photo in result]
        return (paths, False) if with_quality else paths

    # No strong cue: rank weaker lexical similarities. If even these provide no
    # signal, prefer well-described photos, maintaining recent order for ties.
    fuzzy_weights = {}
    def approximate(tag):
        if tag not in fuzzy_weights:
            values = [normalized(tag), *(normalized(a) for a in aliases(tag))]
            tokens = [token for value in values for token in [value, *value.split()] if len(token) >= 2]
            fuzzy_weights[tag] = max((SequenceMatcher(None, cue, token).ratio()
                                      for cue in direct for token in tokens), default=0.)
        return fuzzy_weights[tag]
    weak = []
    for photo in photos:
        scores = index.get(photo.absolute(), {})
        similarities, confidence_values = [], []
        for tag, confidence in scores.items():
            try:
                confidence = min(1., max(0., float(confidence)))
            except (ValueError, TypeError):
                confidence = 1.
            similarity = approximate(tag)
            if similarity >= .3:
                similarities.append(similarity * confidence)
            confidence_values.append(confidence)
        confidence_values.sort(reverse=True)
        weak.append((max(similarities, default=0.), sum(confidence_values[:3]), photo))
    weak.sort(key=lambda row: (row[0], row[1]), reverse=True)
    paths = [photo for _, _, photo in weak[:20]]
    return (paths, True) if with_quality else paths
