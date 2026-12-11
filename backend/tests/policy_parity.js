// policy_parity.js —— 从 stdin 读取策略与 URL 用例，输出扩展侧判定结果，供后端单测比对一致性。

const path = require("path");
const { evaluateLocally } = require(path.join(__dirname, "..", "..", "extension", "policy.js"));

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  input += chunk;
});
process.stdin.on("end", () => {
  const cases = JSON.parse(input || "[]");
  const results = cases.map((c) => {
    const verdict = evaluateLocally(c.url, c.policy);
    return { allowed: Boolean(verdict.allowed), domain: verdict.domain || "", reason: verdict.reason || "" };
  });
  process.stdout.write(JSON.stringify(results));
});
