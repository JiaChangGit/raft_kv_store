# 第 9 節解答

**1.** V1 的報告規則裡，`required_nonempty` 列的鍵只有 `command`（字串）、`metrics` 與 `environment`（物件），剛好都是舊檢查器認得的兩種型別。

**2.** 一條規則要有用，得分得出好壞：好的報告通過、壞的報告被拒絕。舊的檢查器對兩者給出相同的結果，表示它根本沒有在檢查 `runs` 的內容，問題在規則（檢查器怎麼解讀契約），不在報告。

**3.** 少了「報告真的有量測結果」這個保證。量測腳本若出錯、一筆都沒寫進 `runs`，驗收照樣通過，前後對照的數字卻不存在。

**4.** 報告帶著產生時的來源指紋，而驗收前一定會重新產生報告。開發中改了任何檔案，指紋就會不同，這是正常的；預檢要找的是「結構錯了、怎麼重新產生都過不了」的規則。

**練習：實際執行結果（2026-11-15）**

用 `e5f09c2` 的檢查器，對 `e5f09c2` 契約中每一條 `required_nonempty` 只檢查一個鍵。當時用的是 S5 最終驗收產生的真實報告；2026-12-12 改用型別相同的假資料重做，結果相同：

```text
P07 verification.json command: met
P08 benchmark.json command: met
P08 benchmark.json metrics: met
P08 benchmark.json environment: met
...（P10～P14 的 command、isolation、environment 都是 met）
P14 write-benchmark.json runs: NEVER MET (list in the report)
```

只有一條：`write-benchmark.json` 的 `runs`，它在報告裡是清單。其他 20 個鍵都是字串或物件，舊的檢查器處理得了。原因在它的 `validate_report`：只有 `metrics`、`environment` 當成物件檢查，其餘的鍵一律要求是字串，清單永遠不符合。

用假資料的做法，存成 `ex17.py`，以 `.venv/bin/python ex17.py <WORK 目錄>` 執行：

```python
import importlib.util, json, sys
from pathlib import Path

work = Path(sys.argv[1])  # repro.sh 印出的 WORK
spec = importlib.util.spec_from_file_location("old_gate", work / "scripts/verify_gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

# 真實報告裡，每個鍵的值長這樣（型別相同就夠了）
VALUE = {"command": "python ...", "isolation": "each copy builds ...", "metrics": {"p50": 1},
         "environment": {"cpu_count": 16}, "runs": [{"label": "after"}]}

for phase, rules in json.loads((work / "final.json").read_text())["reports"].items():
    for rule in rules if isinstance(rules, list) else [rules]:
        for key in rule.get("required_nonempty", []):
            report = work / "artifacts/reports" / Path(rule["path"]).name
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps({"source_fingerprint": "abc", key: VALUE[key]}))
            try:
                gate.validate_report(report, {"path": rule["path"], "required_nonempty": [key]}, "abc")
                print(f"P{phase} {report.name} {key}: met")
            except ValueError as error:
                print(f"P{phase} {report.name} {key}: NEVER MET ({type(VALUE[key]).__name__} in the report)")
```
