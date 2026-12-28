import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import coco
from tools.miranda import agent as miranda
from tools.miranda.tools.hideko import __main__ as hideko_cli
from tools.miranda.tools.hideko import agent as hideko
from tools.miranda.tools.hideko import server as hideko_server
from tools.miranda.tools.hideko.helpers import configuration_loader as loader
from tools.miranda.tools.hideko.helpers import disc_normalizer as normalizer
from tools.miranda.tools.hideko.helpers import example_index
from tools.miranda.tools.hideko.helpers import html_sanitizer as sanitizer
from tools.miranda.tools.hideko.helpers import json_extractor as extractor


_index_patch = None


def setUpModule() -> None:
    # 実機のインデックスと embedding サーバを使わない(並べ替えなし = ファイル名の順)。
    # 並べ替えを確かめるテストは、インデックスのパスと embed を自分で差し替える
    global _index_patch
    _index_patch = patch.object(example_index, "INDEX_FILE", Path(tempfile.gettempdir()) / "hideko-no-index.json")
    _index_patch.start()


def tearDownModule() -> None:
    _index_patch.stop()


def _llm_response(content: str) -> MagicMock:
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": content}}]}
    response.raise_for_status.return_value = None
    return response


def _unreachable_url() -> str:
    """つながらない LocalAI の URL(空いているポートを一度取って閉じる)。"""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}/v1/chat/completions"


def _example_output(text: str):
    """変換例 (configurations/examples/) のうち、入力が text のものの出力を返す。"""
    [output] = [example["output"] for example in loader.load_examples() if text in example["inputs"]]
    return output


def _collect_identifiers(value, identifiers: list) -> list:
    if isinstance(value, list):
        for item in value:
            _collect_identifiers(item, identifiers)
    elif isinstance(value, dict):
        if "identifier" in value:
            identifiers.append(value["identifier"])
        for item in value.values():
            _collect_identifiers(item, identifiers)
    return identifiers


class HidekoRegistrationTests(unittest.TestCase):
    def test_registered_as_miranda_tool(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        # Coco の LLM 呼び出しには渡さず、Miranda の LLM 呼び出しにだけ渡す
        self.assertNotIn("hideko", names)
        self.assertIn("hideko", miranda.MIRANDA_OWN_TOOL_NAMES)
        self.assertIn("hideko", coco.TOOL_HANDLERS)


class HidekoPromptTests(unittest.TestCase):
    def test_system_prompt_includes_configurations(self) -> None:
        prompt = loader.build_system_prompt()
        self.assertIn("<!-- HIDEKO.md -->", prompt)
        self.assertIn("<!-- rules/normalization.md -->", prompt)
        self.assertIn("<!-- rules/html.md -->", prompt)
        self.assertIn("<!-- knowledge/disc-types.md -->", prompt)
        # 変換例は system prompt ではなく会話として渡す
        self.assertNotIn("<!-- examples/", prompt)
        # knowledge/on_demand/ は必要なときだけ build_messages が足す
        self.assertNotIn("<!-- knowledge/on_demand/", prompt)

    def test_system_prompt_skips_zone_identifier_and_human_documents(self) -> None:
        prompt = loader.build_system_prompt()
        self.assertNotIn("ZoneTransfer", prompt)
        self.assertNotIn("Zone.Identifier", prompt)
        self.assertNotIn("data-source.md -->", prompt)

    def test_examples_are_chat_turns_in_default_shape(self) -> None:
        messages = hideko.build_messages("入力", char_limit=100_000)
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[-1], {"role": "user", "content": "入力"})

        turns = messages[1:-1]
        self.assertGreater(len(turns), 0)
        self.assertEqual([turn["role"] for turn in turns], ["user", "assistant"] * (len(turns) // 2))
        for question, turn in zip(turns[0::2], turns[1::2]):
            output = json.loads(turn["content"])
            [first] = output["discs"]
            if "without_sb" in question["content"]:
                # without_sb の例は Foundation で包まない({"discs": [disc]}。[] は後処理で外す)
                self.assertNotEqual(first["type"], "Foundation")
                continue
            foundation = first
            self.assertEqual(foundation["type"], "Foundation")
            if any(disc.get("type") == "Cable" for disc in foundation["discs"]):
                # Inheritance (Disc → Cable → Disc) の例は指定された形のまま書いてある(2つ目の Disc は後処理で left 116 になる)
                continue
            # 変換例は後処理を通しても位置が変わらない(仕様どおりに書かれている)
            expected = [(disc["left"], disc["top"]) for disc in foundation["discs"]]
            [normalized] = normalizer.normalize_discs([foundation])
            self.assertEqual([(disc["left"], disc["top"]) for disc in normalized["discs"]], expected)

    def test_examples_are_trimmed_to_limit(self) -> None:
        base = len(loader.build_system_prompt()) + len("入力")
        self.assertEqual(len(hideko.build_messages("入力", char_limit=base)), 2)
        self.assertEqual(len(hideko.build_messages("入力", char_limit=0)), 2)

    def test_examples_are_one_file_each_with_pinned_defaults(self) -> None:
        examples = loader.load_examples()
        ids = [example["id"] for example in examples]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(ids), len(set(ids)))
        # create・指定なし(default SailingShip)は入力が何でも渡す
        self.assertEqual({e["input"] for e in examples if e["pinned"]}, {"create", hideko.EMPTY_INPUT_TEXT})

    def test_example_inputs_is_list_of_strings(self) -> None:
        output = {"discs": [{"type": "Sail"}]}
        with tempfile.TemporaryDirectory() as directory:
            examples_dir = Path(directory)
            for name, body in [("01-one", {"inputs": ["a"], "output": output}),
                               ("02-two", {"inputs": ["b", "c"], "output": output}),
                               ("03-empty", {"inputs": [], "output": output}),
                               ("04-mixed", {"inputs": ["d", 1], "output": output}),
                               ("05-string", {"inputs": "e", "output": output}),
                               ("06-old-key", {"input": ["f"], "output": output})]:
                (examples_dir / f"{name}.json").write_text(json.dumps(body), encoding="utf-8")
            with patch.object(loader, "EXAMPLES_DIR", examples_dir), \
                    self.assertLogs(loader.logger, "WARNING") as logs:
                examples = loader.load_examples()
        self.assertEqual([(e["id"], e["inputs"], e["input"]) for e in examples],
                         [("01-one", ["a"], "a"), ("02-two", ["b", "c"], "b")])
        self.assertEqual(len(logs.output), 4)


def _example(id_: str, text, pinned: bool = False) -> dict:
    """load_examples と同じ形の変換例。text は文字列か言い方の配列。"""
    inputs = [text] if isinstance(text, str) else list(text)
    return {"id": id_, "inputs": inputs, "input": inputs[0], "output": {"discs": [{"type": "Sail"}]}, "pinned": pinned}


def _fake_embed(texts, timeout=None):
    """文字の種類で決まる2次元ベクトル(英字なら x 軸、それ以外なら y 軸)。"""
    return [[1.0, 0.0] if text.isascii() else [0.0, 1.0] for text in texts]


class HidekoExampleRankingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.index_file = Path(self.tmp.name) / "indexes" / "examples.embeddings.json"
        self.examples = [_example("01-en", "apple"), _example("02-ja", "りんご"),
                         _example("03-pin", "create", pinned=True)]
        patches = [
            patch.object(example_index, "INDEX_FILE", self.index_file),
            patch.object(loader, "load_examples", return_value=self.examples),
            patch.object(hideko, "load_examples", return_value=self.examples),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def _inputs(self, text: str, **kwargs) -> list[str]:
        messages = hideko.build_messages(text, char_limit=100_000, **kwargs)
        return [m["content"] for m in messages[1:-1:2]]

    def test_build_index_writes_hashes_and_vectors(self) -> None:
        with patch.object(example_index, "embed", side_effect=_fake_embed):
            index = example_index.build_index(self.examples)
        saved = json.loads(self.index_file.read_text(encoding="utf-8"))
        self.assertEqual(saved, index)
        self.assertEqual(saved["model"], example_index.DEFAULT_EMBEDDING_MODEL)
        self.assertEqual([item["id"] for item in saved["items"]], ["01-en", "02-ja", "03-pin"])
        self.assertEqual(saved["items"][1]["inputs"], [{"sha256": example_index.input_hash("りんご"), "embedding": [0.0, 1.0]}])

    def test_list_input_uses_closest_phrasing(self) -> None:
        self.examples[0] = _example("01-both", ["apple", "りんご"])
        self.examples[1] = _example("02-ja", "みかん")
        with patch.object(example_index, "embed", side_effect=_fake_embed):
            index = example_index.build_index(self.examples)
            self.assertEqual(len(index["items"][0]["inputs"]), 2)
            # 英字の入力には "apple"、日本語の入力には "りんご" を入れる(元の例は変えない)
            self.assertEqual(self._inputs("orange"), ["create", "みかん", "apple"])
            self.assertEqual(self._inputs("ぶどう"), ["create", "みかん", "りんご"])
            self.assertEqual(self.examples[0]["input"], "apple")
            # 言い方を足したら作り直すまで類似度を付けない(並べた例の後ろ = 会話では前。言い方は先頭)
            self.examples[0] = _example("01-both", ["apple", "りんご", "林檎"])
            with self.assertLogs(example_index.logger, "WARNING") as logs:
                self.assertEqual(self._inputs("ぶどう"), ["create", "apple", "みかん"])
        self.assertIn("01-both", logs.output[0])
        # 並べ替えられないときはファイル名の順で、言い方は先頭
        self.index_file.unlink()
        self.assertEqual(self._inputs("ぶどう"), ["create", "apple", "みかん"])

    def test_closest_example_comes_last_and_pinned_first(self) -> None:
        with patch.object(example_index, "embed", side_effect=_fake_embed):
            example_index.build_index(self.examples)
            # 日本語の入力: いちばん近い「りんご」が最後(入力の直前)
            self.assertEqual(self._inputs("みかん"), ["create", "apple", "りんご"])
            self.assertEqual(self._inputs("orange"), ["create", "りんご", "apple"])

    def test_limit_keeps_pinned_and_most_similar(self) -> None:
        with patch.object(example_index, "embed", side_effect=_fake_embed):
            example_index.build_index(self.examples)
            base = len(loader.build_system_prompt()) + len("みかん")
            one = len("create") + len(json.dumps(self.examples[0]["output"], ensure_ascii=False))
            # pinned と、いちばん近い1件だけが収まる
            messages = hideko.build_messages("みかん", char_limit=base + one + len("りんご") + one - len("create"))
        self.assertEqual([m["content"] for m in messages[1:-1:2]], ["create", "りんご"])

    def test_falls_back_to_file_order_without_index_or_server(self) -> None:
        # インデックスがない: embedding も呼ばない
        with patch.object(example_index, "embed") as embed:
            self.assertEqual(self._inputs("みかん"), ["create", "apple", "りんご"])
        embed.assert_not_called()
        # embedding サーバに届かない: ファイル名の順(生成は止めない)
        with patch.object(example_index, "embed", side_effect=_fake_embed):
            example_index.build_index(self.examples)
        with patch.object(example_index.requests, "post", side_effect=example_index.requests.ConnectionError("down")), \
                self.assertLogs(example_index.logger, "WARNING"):
            self.assertEqual(self._inputs("みかん"), ["create", "apple", "りんご"])
        # インデックスと違うモデル: 並べ替えない
        with patch.dict(example_index.os.environ, {"HIDEKO_EMBEDDING_MODEL": "other"}), \
                patch.object(example_index, "embed") as embed, \
                self.assertLogs(example_index.logger, "WARNING"):
            self.assertEqual(self._inputs("orange"), ["create", "apple", "りんご"])
        embed.assert_not_called()

    def test_changed_or_new_examples_go_after_ranked_ones(self) -> None:
        with patch.object(example_index, "embed", side_effect=_fake_embed):
            example_index.build_index(self.examples)
            self.examples[0] = _example("01-en", "banana")  # input を変えたがインデックスは古い
            self.examples.append(_example("04-new", "ぶどう"))  # インデックスにない
            with self.assertLogs(example_index.logger, "WARNING") as logs:
                self.assertEqual(self._inputs("みかん"), ["create", "ぶどう", "banana", "りんご"])
        self.assertIn("01-en, 04-new", logs.output[0])

    def test_embed_posts_openai_request_and_normalizes(self) -> None:
        response = MagicMock()
        response.json.return_value = {"data": [{"index": 1, "embedding": [0, 2]}, {"index": 0, "embedding": [3, 4]}]}
        with patch.object(example_index.requests, "post", return_value=response) as post:
            vectors = example_index.embed(["a", "b"])
        self.assertEqual(vectors, [[0.6, 0.8], [0.0, 1.0]])
        self.assertEqual(post.call_args.args[0], example_index.DEFAULT_EMBEDDING_URL)
        self.assertEqual(post.call_args.kwargs["json"], {"model": "bge-m3", "input": ["a", "b"]})
        self.assertEqual(post.call_args.kwargs["timeout"], example_index.DEFAULT_EMBEDDING_TIMEOUT_SECONDS)


class HidekoOnDemandKnowledgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        directory = Path(self.tmp.name)
        (directory / "alpha.md").write_text("---\nkeywords: Alpha, 甲\n---\n\nALPHA BODY\n", encoding="utf-8")
        (directory / "beta.md").write_text("BETA BODY\n", encoding="utf-8")  # keywords なし: 変換例からだけ入る
        (directory / "notes.txt").write_text("not knowledge", encoding="utf-8")
        # _fake_embed では日本語の例どうし・英字の例どうしが同点になり、同点はファイル名の順
        self.examples = [
            {**_example("01-plain", "ふつう"), "knowledge": []},
            {**_example("02-beta", "べーた"), "knowledge": ["beta", "missing"]},
            {**_example("03-one", "one"), "knowledge": []},
            {**_example("04-two", "two"), "knowledge": []},
            {**_example("05-three", "three"), "knowledge": []},
        ]
        patches = [
            patch.object(loader, "ON_DEMAND_DIR", directory),
            patch.object(hideko, "load_examples", return_value=self.examples),
            patch.object(example_index, "INDEX_FILE", directory / "examples.embeddings.json"),
            patch.object(example_index, "embed", side_effect=_fake_embed),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        example_index.build_index(self.examples)

    def _system(self, text: str, char_limit: int = 100_000) -> str:
        return hideko.build_messages(text, char_limit=char_limit)[0]["content"]

    def test_loads_sections_without_front_matter(self) -> None:
        items = loader.load_on_demand_knowledge()
        self.assertEqual([(i["id"], i["keywords"]) for i in items], [("alpha", ["Alpha", "甲"]), ("beta", [])])
        self.assertEqual(items[0]["section"], "<!-- knowledge/on_demand/alpha.md -->\nALPHA BODY")

    def test_keyword_adds_section(self) -> None:
        for text in ("alpha を使う", "ALPHA", "甲の形"):
            with self.subTest(text=text):
                self.assertIn("ALPHA BODY", self._system(text))
        # 英数字の語は語の一部としては数えない
        self.assertNotIn("ALPHA BODY", self._system("alphabet"))

    def test_near_example_adds_its_knowledge(self) -> None:
        # 日本語の入力: 02-beta は上位 3 件(01, 02, 03)に入る
        with self.assertLogs(hideko.logger, "WARNING") as logs:
            self.assertIn("BETA BODY", self._system("ぺ"))
        self.assertIn("missing", logs.output[0])
        # 変換例が枠に収まらなければ、その例の知識も入らない
        base = len(loader.build_system_prompt()) + len("ぺ")
        with self.assertLogs(hideko.logger, "WARNING"):
            system = self._system("ぺ", char_limit=base)
        self.assertNotIn("BETA BODY", system)

    def test_example_outside_top_ranks_adds_no_knowledge(self) -> None:
        # 英字の入力: 上位 3 件は 03〜05。02-beta は枠に入っても知識を付けない
        self.assertEqual(hideko.KNOWLEDGE_EXAMPLE_RANK, 3)
        with self.assertLogs(hideko.logger, "WARNING"):
            messages = hideko.build_messages("x", char_limit=100_000)
        self.assertIn("べーた", [m["content"] for m in messages[1:-1:2]])
        self.assertNotIn("BETA BODY", messages[0]["content"])

    def test_pinned_example_adds_knowledge_regardless_of_rank(self) -> None:
        self.examples.append({**_example("06-pin", "create", pinned=True), "knowledge": ["beta"]})
        with self.assertLogs(hideko.logger, "WARNING"):
            self.assertIn("BETA BODY", self._system("x"))

    def test_unranked_examples_add_no_knowledge(self) -> None:
        with patch.object(example_index, "embed", side_effect=RuntimeError("down")), \
                self.assertLogs(hideko.logger, "WARNING"):
            messages = hideko.build_messages("ぺ", char_limit=100_000)
        self.assertIn("べーた", [m["content"] for m in messages[1:-1:2]])
        self.assertNotIn("BETA BODY", messages[0]["content"])

    def test_example_cost_includes_its_knowledge(self) -> None:
        base = len(loader.build_system_prompt()) + len("ぺ")
        output = len(json.dumps(self.examples[0]["output"], ensure_ascii=False))
        section = len(loader.load_on_demand_knowledge()[1]["section"]) + 2
        plain = len("ふつう") + output
        beta = len("べーた") + output + section
        # 会話の中では、いちばん近い例が最後(入力の直前)
        for limit, expected in ((base + plain + beta - 1, ["ふつう"]), (base + plain + beta, ["べーた", "ふつう"])):
            with self.subTest(limit=limit), self.assertLogs(hideko.logger, "WARNING"):
                messages = hideko.build_messages("ぺ", char_limit=limit)
            self.assertEqual([m["content"] for m in messages[1:-1:2]], expected)
            self.assertLessEqual(sum(len(m["content"]) for m in messages), limit)


class HidekoOnDemandConfigurationTests(unittest.TestCase):
    def test_real_on_demand_knowledge(self) -> None:
        ids = [item["id"] for item in loader.load_on_demand_knowledge()]
        self.assertEqual(ids, ["dcoml", "inheritance", "ready-made"])
        self.assertIn("<!-- knowledge/on_demand/dcoml.md -->", hideko.build_messages("Dcoml を作る")[0]["content"])
        self.assertIn("<!-- knowledge/on_demand/ready-made.md -->",
                      hideko.build_messages("Matrix で議論を整理")[0]["content"])
        # 既定の形の入力は、どの知識の keywords にも当たらない(入るのは、知識を書いた変換例が選ばれたときだけ)
        for item in loader.load_on_demand_knowledge():
            self.assertFalse(loader.mentions("買い物リスト：牛乳、卵、パン", item["keywords"]))

    def test_examples_name_existing_knowledge(self) -> None:
        ids = {item["id"] for item in loader.load_on_demand_knowledge()}
        for example in loader.load_examples():
            self.assertLessEqual(set(example["knowledge"]), ids, example["id"])


class HidekoParseTests(unittest.TestCase):
    def test_accepts_wrapped_object_bare_array_and_code_fence(self) -> None:
        self.assertEqual(extractor.parse_discs('{"discs": [{"type": "Sail"}]}'), [{"type": "Sail"}])
        self.assertEqual(extractor.parse_discs('[{"type": "Sail"}]'), [{"type": "Sail"}])
        self.assertEqual(
            extractor.parse_discs('はい。\n```json\n{"discs": []}\n```'),
            [],
        )

    def test_accepts_single_disc_object(self) -> None:
        # LLM が {"discs": …} で包まず disc を直接返したとき。Magazine 自身の discs と取り違えない
        self.assertEqual(extractor.parse_discs('{"type": "Magazine", "discs": [[]]}'), {"type": "Magazine", "discs": [[]]})

    def test_rejects_non_disc_json(self) -> None:
        for content in ("", "no json", '{"foo": 1}', "42"):
            with self.assertRaises(ValueError):
                extractor.parse_discs(content)


class HidekoPostprocessTests(unittest.TestCase):
    def test_top_level_is_wrapped_in_single_foundation(self) -> None:
        discs = normalizer.normalize_discs([
            {"type": "Sail", "contentsForFrontInner": "a"},
            {"type": "Foundation", "identifier": "id-lane-", "top": 10, "discs": [{"type": "Disc", "contentsForFrontInner": "b"}]},
            {"type": "MetalTape", "height": 100},
            {"type": "Foundation", "discs": [{"type": "Sail", "contentsForFrontInner": "c"}]},
        ])
        self.assertEqual(len(discs), 1)
        foundation = discs[0]
        self.assertEqual((foundation["type"], foundation["identifier"], foundation["top"]), ("Foundation", "id-lane-1", 10))
        self.assertEqual(
            [(disc["type"], disc.get("contentsForFrontInner")) for disc in foundation["discs"]],
            [("Sail", "a"), ("Disc", "b"), ("MetalTape", None), ("Sail", "c")],
        )

        [created] = normalizer.normalize_discs([{"type": "Sail"}])
        self.assertEqual({key: created[key] for key in ("type", "top", "left")}, {"type": "Foundation", "top": 0, "left": 0})
        self.assertEqual(normalizer.normalize_discs([]), [{**normalizer.DEFAULT_FOUNDATION, "identifier": "id-lane-1", "discs": []}])

    def test_single_foundation_is_kept(self) -> None:
        [foundation] = normalizer.normalize_discs([{"type": "Foundation", "left": 5, "discs": []}])
        self.assertEqual((foundation["left"], foundation["identifier"]), (5, "id-lane-1"))

    def test_pairs_under_foundation_are_aligned(self) -> None:
        [foundation] = normalizer.normalize_discs([
            {"type": "Foundation", "top": 0, "discs": [
                {"type": "Sail", "left": 10, "top": 0},
                {"type": "Disc", "left": "116", "top": "0"},
                {"type": "Sail", "left": 0, "top": 50},
                {"type": "Hand", "left": 200, "top": 120},
                {"type": "Disc", "left": 150, "top": 50},
                {"type": "Sail", "left": 0, "top": 0},
                {"type": "Disc", "left": 0, "top": 0},
                {"type": "Disc", "left": 0, "top": 0},
            ]},
        ])
        positions = [(disc["type"], disc["left"], disc["top"]) for disc in foundation["discs"]]
        self.assertEqual(positions, [
            ("Sail", 0, 0), ("Disc", 0, 0),        # 1組目
            ("Sail", 116, 0),                      # 2組目
            ("Hand", 200, 120),                    # ペア以外はそのまま
            ("Disc", 116, 0),                      # 2組目の Disc(間に Hand があっても同じ組)
            ("Sail", 232, 0), ("Disc", 232, 0),    # 3組目
            ("Disc", 348, 0),                      # Sail のない Disc は新しい組
        ])

        [wrapper] = normalizer.normalize_discs([{"type": "Magazine", "discs": [[{"type": "Disc", "left": 3, "top": 20}]]}])
        nested = wrapper["discs"][0]["discs"][0][0]
        self.assertEqual((nested["left"], nested["top"]), (3, 20))

    def test_magazine_flat_discs_become_nested(self) -> None:
        def inner(magazine_discs):
            [foundation] = normalizer.normalize_discs([{"type": "Magazine", "discs": magazine_discs}])
            return [[d["type"] for d in group] for group in foundation["discs"][0]["discs"]]

        sail, disc = {"type": "Sail"}, {"type": "Disc"}
        # フラット(実際に返ってきた形) → 1つの内側配列に包む
        self.assertEqual(inner([sail, disc, sail, disc]), [["Sail", "Disc", "Sail", "Disc"]])
        # 既に配列の配列 → そのまま
        self.assertEqual(inner([[sail], [disc]]), [["Sail"], ["Disc"]])
        # 混在 → 連続する disc だけをまとめる
        self.assertEqual(inner([sail, [disc], disc, sail]), [["Sail"], ["Disc"], ["Disc", "Sail"]])

        [foundation] = normalizer.normalize_discs([{"type": "PastOrFuture", "isPast": True, "discs": [disc]}])
        self.assertIsInstance(foundation["discs"][0]["discs"][0], list)

    def test_without_sb_removes_array(self) -> None:
        # Foundation で包まず、[] を外す。Magazine の discs は配列の配列にする
        disc = normalizer.normalize_without_sb(
            [{"type": "Magazine", "identifier": "id-", "discs": [{"type": "Disc"}, {"type": "Disc"}]}],
        )
        self.assertEqual((disc["type"], disc["identifier"]), ("Magazine", "id-1"))
        self.assertEqual([[d["identifier"] for d in group] for group in disc["discs"]], [["id-2", "id-3"]])

        # 包まれずに disc が直接返っても同じ
        self.assertEqual(normalizer.normalize_without_sb({"type": "Sail", "left": "5"}),
                         {"type": "Sail", "left": 5, "identifier": "id-1"})
        # 0個・2個以上は内容を捨てずに配列のまま(Foundation では包まない)
        self.assertEqual(normalizer.normalize_without_sb([]), [])
        self.assertEqual([d["type"] for d in normalizer.normalize_without_sb([{"type": "Sail"}, {"type": "Disc"}])],
                         ["Sail", "Disc"])

    def test_identifiers_are_unique_across_nesting(self) -> None:
        discs = normalizer.normalize_discs([
            {"type": "Foundation", "identifier": "id-lane-", "discs": [
                {"type": "Sail", "identifier": "id-"},
                {"type": "Magazine", "identifier": "id-", "discs": [[{"type": "Disc"}, {"type": "Disc", "idenfitier": "x"}]]},
                {"type": "DiscForReadyMade", "subType": "SailingShip", "sailingShip": {"discs": [{"type": "Disc", "identifier": "id-"}]}},
            ]},
        ])

        identifiers = _collect_identifiers(discs, [])
        self.assertEqual(len(identifiers), 7)
        self.assertEqual(len(set(identifiers)), 7)
        self.assertEqual(discs[0]["identifier"], "id-lane-1")
        self.assertNotIn("idenfitier", discs[0]["discs"][1]["discs"][0][1])

    def test_numeric_strings_become_numbers(self) -> None:
        [foundation] = normalizer.normalize_discs([
            {"type": "Hand", "left": "155", "top": "-20", "width": "1.5", "height": 50, "contentsForFrontOuter": "100"}
        ])
        [hand] = foundation["discs"]
        self.assertEqual((hand["left"], hand["top"], hand["width"], hand["height"]), (155, -20, 1.5, 50))
        self.assertEqual(hand["contentsForFrontOuter"], "100")

    def test_dangerous_html_is_removed(self) -> None:
        cases = {
            "a<script>alert(1)</script>b": "ab",
            "<SCRIPT src='x.js'></SCRIPT>ok": "ok",
            "<img src='https://razor-edge.net/r/a.png' onerror=\"alert(1)\">": "<img src='https://razor-edge.net/r/a.png'>",
            "<img/onerror=alert(1) src=x>": "<img src=x>",
            "<div ONCLICK='x()' class='nowrap'>t</div>": "<div class='nowrap'>t</div>",
            "<a href='javascript:alert(1)'>x</a>": "<a>x</a>",
            "<a href=\" JaVaScRiPt:alert(1)\">x</a>": "<a>x</a>",
            "<a href='java&#x09;script&#58;alert(1)'>x</a>": "<a>x</a>",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(sanitizer.sanitize_html(source), expected)

    def test_safe_html_is_kept_as_is(self) -> None:
        source = "<div class='nowrap'><span class=\"var\">x</span><span title='t'>y</span><br></div>"
        self.assertEqual(sanitizer.sanitize_html(source), source)
        [foundation] = normalizer.normalize_discs([{"type": "Carousel", "contents": [{"html": "<b onclick='x'>a</b>"}]}])
        self.assertEqual(foundation["discs"][0]["contents"], [{"html": "<b>a</b>"}])


class HidekoGenerateTests(unittest.TestCase):
    def test_generates_postprocessed_json_string(self) -> None:
        content = json.dumps({"discs": [
            {"type": "Sail", "identifier": "id-", "left": "0", "contentsForFrontInner": "主題<script>x</script>"},
            {"type": "Disc", "identifier": "id-", "left": 150, "contentsForFrontInner": "内容"},
        ]}, ensure_ascii=False)
        with patch.object(hideko.requests, "post", return_value=_llm_response(content)) as post:
            result = json.loads(hideko.hideko("主題の Sail を1つ"))

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_tokens"], hideko.DEFAULT_MAX_TOKENS)
        self.assertEqual(payload["messages"][-1], {"role": "user", "content": "主題の Sail を1つ"})
        [foundation] = result
        sail, disc = foundation["discs"]
        self.assertEqual((sail["identifier"], sail["left"], sail["contentsForFrontInner"]), ("id-1", 0, "主題"))
        self.assertEqual((disc["identifier"], disc["left"], disc["top"]), ("id-2", 0, 0))

    def test_max_tokens_can_be_overridden(self) -> None:
        with (
            patch.dict(hideko.os.environ, {"HIDEKO_MAX_TOKENS": "500"}),
            patch.object(hideko.requests, "post", return_value=_llm_response('{"discs": []}')) as post,
        ):
            hideko.generate_discs("x")
        self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], 500)

    def test_retries_once_on_invalid_output(self) -> None:
        responses = [_llm_response("すみません"), _llm_response('{"discs": [{"type": "Sail"}]}')]
        with patch.object(hideko.requests, "post", side_effect=responses) as post:
            result = hideko.generate_discs("Sail")

        self.assertEqual(post.call_count, 2)
        retry_messages = post.call_args.kwargs["json"]["messages"]
        self.assertEqual(retry_messages[-3], {"role": "user", "content": "Sail"})
        self.assertEqual(retry_messages[-2], {"role": "assistant", "content": "すみません"})
        self.assertEqual(result[0]["discs"], [{"type": "Sail", "identifier": "id-1", "left": 0, "top": 0}])

    def test_raises_after_second_invalid_output(self) -> None:
        with patch.object(hideko.requests, "post", return_value=_llm_response("no json")):
            with self.assertRaises(ValueError):
                hideko.generate_discs("Sail")

    def test_default_sailing_ship_examples_reach_llm(self) -> None:
        # create・空の入力(「指定なし」)は LLM に任せる。既定の文字数上限でも変換例が LLM に渡る
        default_ship = _example_output("create")
        self.assertEqual(_example_output(hideko.EMPTY_INPUT_TEXT), default_ship)
        [foundation] = default_ship["discs"]
        self.assertEqual(
            [(d["type"], d["left"], d["top"], d["contentsForFrontInner"]) for d in foundation["discs"]],
            [("Sail", 0, 0, ""), ("Disc", 0, 0, ""), ("Sail", 116, 0, ""), ("Disc", 116, 0, "")],
        )
        for text in ("create", hideko.EMPTY_INPUT_TEXT, "Magazine without_sb"):
            with self.subTest(text=text):
                messages = hideko.build_messages(text)
                self.assertIn({"role": "user", "content": text}, messages[1:-1])

    def test_create_goes_to_llm(self) -> None:
        content = json.dumps(_example_output("create"))
        with patch.object(hideko.requests, "post", return_value=_llm_response(content)) as post:
            [foundation] = hideko.generate_discs("create")
        post.assert_called_once()
        self.assertEqual((foundation["type"], foundation["identifier"]), ("Foundation", "id-lane-1"))
        self.assertEqual([d["identifier"] for d in foundation["discs"]], ["id-1", "id-2", "id-3", "id-4"])

    def test_without_sb_returns_disc_without_array(self) -> None:
        # without_sb はコードで判定し、LLM が返した {"discs": [disc]} の [] を外す
        content = json.dumps(_example_output("Magazine without_sb"))
        for text in ("Magazine without_sb", "Magazine WITHOUT_SB"):
            with self.subTest(text=text), \
                    patch.object(hideko.requests, "post", return_value=_llm_response(content)) as post:
                result = json.loads(hideko.hideko(text))
            # LLM には without_sb を残したまま渡す(プロンプトのルールで Foundation に包まないようにする)
            self.assertEqual(post.call_args.kwargs["json"]["messages"][-1]["content"], text)
            self.assertEqual(result, {"type": "Magazine", "identifier": "id-1", "top": 0, "left": 0, "discs": [[]]})

        # without_sb がなければ SailingShip(Foundation に包む)
        for text in ("Magazine", "Magazine without sb", "Magazine without_sbx"):
            with self.subTest(text=text), \
                    patch.object(hideko.requests, "post", return_value=_llm_response(content)):
                [foundation] = hideko.generate_discs(text)
            self.assertEqual(foundation["type"], "Foundation")

    def test_disc_returned_without_wrapper_is_sailing_ship(self) -> None:
        # LLM が {"discs": …} で包まず disc を直接返しても、SailingShip(配列)として扱う
        content = json.dumps({"type": "Foundation", "discs": [{"type": "Sail"}]})
        with patch.object(hideko.requests, "post", return_value=_llm_response(content)):
            [foundation] = hideko.generate_discs("x")
        self.assertEqual(foundation["identifier"], "id-lane-1")

    def test_empty_text_is_sent_to_llm_as_placeholder(self) -> None:
        # 空の入力も LLM に任せる。空のままでは LLM が答えられないので「指定なし」を送る
        content = json.dumps(_example_output("create"))
        for text in (None, "", "  \n"):
            with self.subTest(text=text), \
                    patch.object(hideko.requests, "post", return_value=_llm_response(content)) as post:
                hideko.generate_discs(text)
            post.assert_called_once()
            self.assertEqual(post.call_args.kwargs["json"]["messages"][-1],
                             {"role": "user", "content": hideko.EMPTY_INPUT_TEXT})

    def test_inheritance_goes_to_llm_and_is_normalized(self) -> None:
        # Inheritance(抽象と具体の関係)もコードで特別扱いせず LLM に任せ、後処理も通す
        self.assertIn("<!-- knowledge/on_demand/inheritance.md -->",
                      hideko.build_messages("Inheritance", char_limit=100_000)[0]["content"])
        example = _example_output("Inheritance")
        [foundation] = example["discs"]
        self.assertEqual([d["type"] for d in foundation["discs"]], ["Disc", "Cable", "Disc"])
        self.assertEqual(foundation["discs"][0]["z"], 100)  # 1つ目が抽象
        with patch.object(hideko.requests, "post", return_value=_llm_response(json.dumps(example))) as post:
            [normalized] = hideko.generate_discs("Inheritance")
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs["json"]["messages"][-1], {"role": "user", "content": "Inheritance"})
        self.assertEqual((normalized["type"], normalized["identifier"]), ("Foundation", "id-lane-1"))
        self.assertEqual(
            [(d["type"], d["identifier"], d["left"], d["top"]) for d in normalized["discs"]],
            [("Disc", "id-1", 0, 0), ("Cable", "id-2", 0, 0), ("Disc", "id-3", 116, 0)],
        )

    def test_rejects_non_string_text(self) -> None:
        with self.assertRaises(ValueError):
            hideko.generate_discs(123)

    def test_llm_failure_is_reported(self) -> None:
        with patch.object(hideko.requests, "post", side_effect=hideko.requests.ConnectionError("down")):
            with self.assertRaises(RuntimeError):
                hideko.generate_discs("Sail")

    def test_miranda_handler_returns_list_not_string(self) -> None:
        discs = [{"type": "Foundation", "identifier": "id-lane-1", "discs": []}]
        with patch.object(miranda, "generate_discs", return_value=discs) as call:
            result = miranda.MIRANDA_TOOL_HANDLERS["hideko"]({"text": "t"})
        call.assert_called_once_with("t")
        self.assertIs(result, discs)
        # Coco が結果を JSON にしても、二重にエスケープされない
        self.assertNotIn('\\"', json.dumps({"tool_result": result}, ensure_ascii=False))


class HidekoCliTests(unittest.TestCase):
    HIDEKO_DIR = Path(__file__).resolve().parent.parent / "tools" / "miranda" / "tools" / "hideko"

    def test_main_joins_args_into_one_text(self) -> None:
        with patch.object(hideko_cli, "generate_discs", return_value=[{"type": "Foundation", "discs": []}]) as call, \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            code = hideko_cli.main(["青い", "船"])
        self.assertEqual(code, 0)
        call.assert_called_once_with("青い 船")
        self.assertEqual(json.loads(out.getvalue()), [{"type": "Foundation", "discs": []}])
        self.assertIn('\n  {\n    "type"', out.getvalue())  # インデント付きで出す

    def test_main_without_text_is_passed_to_generate_discs(self) -> None:
        # 引数が空でも generate_discs に渡す(LLM に任せる)
        for argv in ([], [""], ["  "]):
            with self.subTest(argv=argv), \
                    patch.object(hideko_cli, "generate_discs", return_value=[]) as call, \
                    patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(hideko_cli.main(argv), 0)
            call.assert_called_once_with("")

    def test_main_reports_llm_error(self) -> None:
        with patch.object(hideko_cli, "generate_discs", side_effect=RuntimeError("down")), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(hideko_cli.main(["x"]), 1)
        self.assertIn("down", err.getvalue())

    def test_run_directory_without_miranda(self) -> None:
        # すべての入力が LLM を通るので、つながらない LocalAI を指定して、起動とエラーの報告までを確かめる
        import os

        result = subprocess.run(
            [sys.executable, str(self.HIDEKO_DIR), "create"],
            capture_output=True, text=True, cwd=tempfile.gettempdir(), timeout=60,
            env={**os.environ, "LOCALAI_URL": _unreachable_url()},
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("hideko: Hideko LLM request failed", result.stderr)

        # Miranda / Coco のモジュールを読み込んでいないこと
        probe = (
            "import runpy, sys\n"
            f"import os; os.environ['LOCALAI_URL'] = {_unreachable_url()!r}\n"
            "sys.argv = ['hideko', 'create']\n"
            "try:\n"
            f"    runpy.run_path({str(self.HIDEKO_DIR)!r}, run_name='__main__')\n"
            "except SystemExit:\n"
            "    pass\n"
            "loaded = [m for m in sys.modules if 'miranda' in m or m == 'coco']\n"
            "print(loaded, file=sys.stderr)\n"
            "sys.exit(1 if loaded else 0)\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True, text=True, cwd=tempfile.gettempdir(), timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class HidekoServerTests(unittest.TestCase):
    SERVER_PATH = HidekoCliTests.HIDEKO_DIR / "server.py"

    def test_create_discs_returns_generated_json_as_is(self) -> None:
        discs = [{"type": "Foundation", "discs": []}]
        with patch.object(hideko_server, "generate_discs", return_value=discs) as call:
            result = hideko_server.create_discs(hideko_server.HidekoRequest(text="青い船"))
        call.assert_called_once_with("青い船")
        self.assertEqual(json.loads(result.body), discs)
        self.assertEqual(result.media_type, "application/json")
        self.assertIn('\n  {\n    "type"', result.body.decode("utf-8"))  # インデント付きで出す

    def test_null_or_empty_text_is_passed_to_generate_discs(self) -> None:
        # text が null・空文字でも generate_discs に渡す(LLM に任せる)
        for text in (None, "", "  \n"):
            with self.subTest(text=text), \
                    patch.object(hideko_server, "generate_discs", return_value=[]) as call:
                hideko_server.create_discs(hideko_server.HidekoRequest(text=text))
            call.assert_called_once_with(text)

    def test_invalid_input_is_400(self) -> None:
        with patch.object(hideko_server, "generate_discs", side_effect=ValueError("bad")):
            with self.assertRaises(hideko_server.HTTPException) as caught:
                hideko_server.create_discs(hideko_server.HidekoRequest(text="x"))
        self.assertEqual(caught.exception.status_code, 400)

    def test_llm_error_is_502(self) -> None:
        with patch.object(hideko_server, "generate_discs", side_effect=RuntimeError("down")):
            with self.assertRaises(hideko_server.HTTPException) as caught:
                hideko_server.create_discs(hideko_server.HidekoRequest(text="x"))
        self.assertEqual(caught.exception.status_code, 502)
        self.assertIn("down", caught.exception.detail)

    def test_run_server_process(self) -> None:
        # すべての入力が LLM を通るので、つながらない LocalAI を指定して、起動・CORS・エラー応答までを確かめる
        import os
        import socket
        import time

        import requests

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {**os.environ, "HIDEKO_PORT": str(port), "HIDEKO_CORS_ORIGINS": "http://example.test",
               "LOCALAI_URL": _unreachable_url()}
        process = subprocess.Popen(
            [sys.executable, str(self.SERVER_PATH)],
            cwd=tempfile.gettempdir(), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(100):
                try:
                    if requests.get(f"{base}/health", timeout=1).json() == {"status": "ok"}:
                        break
                except requests.RequestException:
                    time.sleep(0.2)
            else:
                self.fail("server did not start")

            response = requests.post(
                f"{base}/hideko", json={"text": "create"},
                headers={"Origin": "http://example.test"}, timeout=30,
            )
            self.assertEqual(response.status_code, 502, response.text)
            self.assertIn("Hideko LLM request failed", response.json()["detail"])
            self.assertEqual(response.headers.get("access-control-allow-origin"), "http://example.test")

            # text: null も受け付けて LLM に送る(422 にならない)
            self.assertEqual(requests.post(f"{base}/hideko", json={"text": None}, timeout=30).status_code, 502)
            # text キーの省略は想定しない(422)
            self.assertEqual(requests.post(f"{base}/hideko", json={}, timeout=30).status_code, 422)
        finally:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
