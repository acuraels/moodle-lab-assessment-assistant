// node --experimental-strip-types --test tests/rubric.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readCriteria, buildRubric } from "../src/features/teacher/rubric.ts";

const row = { name: " Решение ", score: "2,5", description: " Проверить результат " };

test("serializes numeric scores and omits blank descriptions", () => {
  const { text, total } = buildRubric([row, { name: "Стиль", score: "1", description: " " }]);
  assert.equal(total, 3.5);
  assert.deepEqual(JSON.parse(text).criteria, [
    { name: "Решение", max_score: 2.5, description: "Проверить результат" },
    { name: "Стиль", max_score: 1 },
  ]);
});

test("keeps extended fields when editing a saved rubric", () => {
  const criterion = { name: "Тест", max_score: 5, scoring: "binary", verification: { cases: [] } };
  const rows = readCriteria(JSON.stringify({ criteria: [criterion] }));
  rows[0].name = "Новое";
  assert.deepEqual(JSON.parse(buildRubric(rows).text).criteria[0], { ...criterion, name: "Новое" });
});

test("distinguishes empty material from qualitative text", () => {
  assert.deepEqual(readCriteria(""), []);
  assert.equal(buildRubric([]).text, "");
  assert.equal(readCriteria("Корректность — 5 баллов"), null);
});

test("blocks invalid scales", () => {
  for (const patch of [{ name: " " }, { score: "" }, { score: "-1" }, { score: "abc" },
    { score: "0" }, { score: "1000001" }, { description: "x".repeat(4001) }]) {
    assert.ok(buildRubric([{ ...row, ...patch }]).error);
  }
  assert.ok(buildRubric([row, { ...row, name: "Решение" }]).error);
  assert.ok(buildRubric([row, { ...row, name: "Стиль", score: "1000000" }]).error);
});
