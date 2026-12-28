# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Local Japanese album titles from contrastive statistics over saved image tags."""
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from heapq import nlargest
import json
import re
import sqlite3
from threading import Lock

from crustel.core.config_manager import ELAN_MODEL, QWEN_MODEL, TRANSLATION_MODELS
from crustel.core.tag_aliases import japanese_terms

ELAN_FILES = ("source.spm", "target.spm", "vocab.json", "special_tokens_map.json",
              "tokenizer_config.json", "generation_config.json")
DATABASE = "category_names.sqlite3"
naming_lock = Lock()


def profiles(locations, index):
    totals = defaultdict(Counter)
    sizes = Counter()
    for path, (top, sub, _) in locations.items():
        scores = index.get(path.absolute(), {})
        for key in ((), (top,), (top, sub)):
            totals[key].update(scores)
            sizes[key] += 1
    for key, scores in totals.items():
        if not key:
            continue
        parent = key[:-1]
        if sizes[parent] == sizes[key]:
            parent = ()
        others = sizes[parent] - sizes[key]

        def weight(tag):
            local = scores[tag] / sizes[key]
            background = (totals[parent][tag] - scores[tag]) / max(1, others)
            return local * (1 - .9 * background)

        tags = nlargest(8, scores, key=lambda tag: (weight(tag), tag))
        yield key, {tag: round(weight(tag), 3) for tag in tags}


def similar(before, after):
    overlap = sum(min(value, after.get(tag, 0)) for tag, value in before.items())
    return 2 * overlap >= .75 * (sum(before.values()) + sum(after.values()))


def clean_title(text):
    name = text.split("」", 1)[0].strip().strip('「」『』 "。*、・')
    name = "、".join(dict.fromkeys(part.strip() for part in name.split("、") if part.strip()))
    # A mixed-language ending can follow an otherwise usable Japanese title.
    name = re.sub(r"[の・、 ]+[A-Za-z][A-Za-z ]*$", "", name)
    name = re.sub(r"(?<=[ぁ-んァ-ヶ一-龥ー]) +(?=[ぁ-んァ-ヶ一-龥])", "・", name)
    if re.fullmatch(r"[ぁ-んァ-ヶ一-龥々0-9・＆ー〜＋、]{1,18}", name) and re.search(r"[ぁ-んァ-ヶ一-龥]", name):
        return name
    return ""


class DownloadRequired(Exception):
    """Missing local files. Only the UI may authorize a download."""


def model_folder(root, model, *, download=False):
    revision = TRANSLATION_MODELS[model][0]
    files = ["config.json", "model.safetensors"]
    files.extend(ELAN_FILES if model == ELAN_MODEL else ["tokenizer.json"])
    cache = root / "models"
    folder = cache / ("models--" + model.replace("/", "--")) / "snapshots" / revision
    if not all((folder / name).is_file() for name in files):
        if not download:
            raise DownloadRequired(model)
        from huggingface_hub import snapshot_download
        snapshot_download(model, revision=revision, cache_dir=cache, allow_patterns=files)
        if not all((folder / name).is_file() for name in files):
            raise FileNotFoundError(folder)
    return folder


def words(tags, count):
    return ", ".join(re.sub(r"[^\w +()-]", "", tag.replace("_", " "))[:48] for tag in list(tags)[:count])


class Translator:
    batch_size = 16

    def __init__(self, root):
        folder = model_folder(root, ELAN_MODEL)
        from transformers.models.marian.modeling_marian import MarianMTModel
        from transformers.models.marian.tokenization_marian import MarianTokenizer

        self.tokenizer = MarianTokenizer.from_pretrained(folder, local_files_only=True)
        self.model = MarianMTModel.from_pretrained(folder, local_files_only=True, use_safetensors=True).eval()

    def translate_tags(self, tags):
        return self.batch([([tag], False) for tag in tags])

    def batch(self, requests):
        import torch

        text = [words(tags, 2 if broad else 3) for tags, broad in requests]
        inputs = self.tokenizer(text, padding=True, return_tensors="pt", truncation=True, max_length=192)
        with torch.inference_mode():
            output = self.model.generate(**inputs, max_length=20, num_beams=2)
        return self.tokenizer.batch_decode(output, skip_special_tokens=True)


class Generator:
    batch_size = 1

    def __init__(self, root):
        folder = model_folder(root, QWEN_MODEL)
        import torch
        from tokenizers import Tokenizer
        from transformers.models.qwen3.modeling_qwen3 import Qwen3ForCausalLM

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        model = Qwen3ForCausalLM.from_pretrained(folder, local_files_only=True,
                                                use_safetensors=True, dtype=torch.float32).eval()
        # Preserve the small model's Japanese output quality with FP16 packed weights.
        self.model = torch.ao.quantization.quantize_dynamic(
            model, {torch.nn.Linear}, dtype=torch.float16, inplace=True)

    def batch(self, requests):
        return [self(tags, broad) for tags, broad in requests]

    def translate_tags(self, tags):
        return [self([tag], False, translate=True) for tag in tags]

    def __call__(self, tags, broad, translate=False):
        import torch

        text = words(tags, 3 if broad else 5)
        instruction = "この画像タグを短い日本語の名詞に翻訳してください。" if translate else "次のタグから日本語で短い写真タイトルを作ってください。"
        prefix = "日本語" if translate else "タイトル"
        prompt = (f"<|im_start|>user\n{instruction}\n{text}"
                  f"<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n{prefix}：「")
        ids = torch.tensor([self.tokenizer.encode(prompt).ids])
        with torch.inference_mode():
            result = self.model.generate(ids, attention_mask=torch.ones_like(ids), max_new_tokens=24,
                                         do_sample=False, pad_token_id=self.model.config.eos_token_id)
        return self.tokenizer.decode(result[0, ids.shape[1]:].tolist())


@lru_cache(maxsize=1)
def get_generator(root, model):
    return Translator(root) if model == ELAN_MODEL else Generator(root)


def naming_input(key, profile, model):
    # Numeric prefixes are sort keys, not words for the translation model.
    subject = " ".join(word for word in re.split(r"[_\s]+", key[-1]) if not word.isdigit())
    if not subject:
        return list(profile)
    if model == QWEN_MODEL and profile:
        return list(profile)
    if len(key) == 1:
        return [subject]
    # Keep the category as the subject even if other attributes dominate its photos.
    return [subject, *(tag for tag in profile if tag.replace("_", " ") != subject)][:2]


def translate_tags(db, root, model, tags, stopped, publish):
    version = "tag-1:" + TRANSLATION_MODELS[model][0]
    pending, cached = [], {}
    for tag in tags:
        token = json.dumps(("tag", model, tag))
        record = db.execute("SELECT title FROM titles WHERE category=? AND version=?", (token, version)).fetchone()
        if record and record[0]:
            cached[tag] = record[0]
        else:
            pending.append((tag, token))
    if cached:
        publish(cached)
    if not pending or stopped():
        return
    engine = get_generator(root, model)
    for start in range(0, len(pending), engine.batch_size):
        if stopped():
            return
        batch = pending[start:start + engine.batch_size]
        results = engine.translate_tags([tag for tag, _ in batch])
        if stopped():
            return
        translated, failed = {}, []
        with db:
            for (tag, token), text in zip(batch, results, strict=True):
                name = clean_title(text)
                if name:
                    translated[tag] = name
                    db.execute("INSERT OR REPLACE INTO titles VALUES (?,?,?,?)", (token, version, "{}", name))
                else:
                    failed.append((tag, token))
        if translated:
            publish(translated)
        if failed and not stopped():
            recovered = split_translation(db, engine, version, failed, stopped)
            if recovered:
                publish(recovered)


def split_translation(db, engine, version, failed, stopped):
    """Retry rejected compound tags word by word: dictionary first, then the model.

    Only tags the model already failed on are split, and a tag is kept only when
    every word resolves and the joined name passes clean_title.
    """
    plans, parts, unknown = {}, {}, []
    for tag, _ in failed:
        words = re.findall(r"[a-z0-9]+", tag.lower())
        if len(words) < 2:
            continue
        plans[tag] = words
        for word in words:
            if word.isdigit() or word in parts or word in unknown:
                continue
            terms = japanese_terms(word)
            if terms:
                parts[word] = terms[0]
            else:
                unknown.append(word)
    for start in range(0, len(unknown), engine.batch_size):
        if stopped():
            return {}
        chunk = unknown[start:start + engine.batch_size]
        for word, text in zip(chunk, engine.translate_tags(chunk), strict=True):
            name = clean_title(text)
            if name:
                parts[word] = name
    if stopped():
        return {}
    recovered = {}
    with db:
        for tag, token in failed:
            words = plans.get(tag)
            if not words or not all(word.isdigit() or word in parts for word in words):
                continue
            name = clean_title("".join(word if word.isdigit() else parts[word] for word in words))
            if name:
                recovered[tag] = name
                db.execute("INSERT OR REPLACE INTO titles VALUES (?,?,?,?)", (token, version, "{}", name))
    return recovered


def generate(root, locations, index, stopped, publish, model=ELAN_MODEL, *, tags=(), publish_tags=None):
    version = ("ja-2:" if model == ELAN_MODEL else "ja-1:") + TRANSLATION_MODELS[model][0]
    with naming_lock:
        if stopped():
            return
        path = root / DATABASE
        if path.is_symlink():
            raise OSError(path)
        titles, pending = {}, []
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS titles (category TEXT PRIMARY KEY, "
                       "version TEXT, profile TEXT, title TEXT)")
            for key, profile in profiles(locations, index):
                # Keep the original Qwen cache keys readable after upgrading.
                token = json.dumps(key if model == QWEN_MODEL else (model, *key))
                row = db.execute("SELECT profile,title FROM titles WHERE category=? AND version=?",
                                 (token, version)).fetchone()
                if row and clean_title(row[1]) and similar(json.loads(row[0]), profile):
                    titles[key] = clean_title(row[1])
                else:
                    pending.append((key, token, profile))
            if titles:
                publish(titles.copy())
            if pending and not stopped():
                generator = get_generator(root, model)
                size = generator.batch_size
                for start in range(0, len(pending), size):
                    if stopped():
                        return
                    batch = pending[start:start + size]
                    requests = [(naming_input(key, profile, model), len(key) == 1) for key, _, profile in batch]
                    names = [clean_title(text) for text in generator.batch(requests)]
                    retry = [i for i, name in enumerate(names) if not name and len(requests[i][0]) > 1]
                    if retry and not stopped():
                        short = [(list(requests[i][0])[:1], False) for i in retry]
                        for i, text in zip(retry, generator.batch(short), strict=True):
                            names[i] = clean_title(text)
                    if stopped():
                        return
                    with db:
                        for (key, token, profile), title in zip(batch, names, strict=True):
                            if not title:
                                continue
                            db.execute("INSERT OR REPLACE INTO titles VALUES (?,?,?,?)",
                                       (token, version, json.dumps(profile), title))
                            titles[key] = title
                    publish(titles.copy())
            if tags and not stopped():
                translate_tags(db, root, model, tags, stopped, publish_tags)
