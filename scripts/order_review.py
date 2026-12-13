"""Read-only review evidence. Does not approve maps or change order state."""
import hashlib
import json
import sys
from pathlib import Path


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def reflect(folder):
    root = Path(folder).resolve()
    def read(name):
        return json.loads((root / name).read_text(encoding="utf-8-sig"))
    state, report = read("task_state.json"), read("quality_report.json")
    preview = Path(state["preview"]).resolve()
    if preview.parent != root / "previews" or not preview.is_file():
        raise ValueError("预览不在当前订单内或缺失")
    if digest(preview) != state["preview_hash"] or state["preview_hash"] != report["preview_hash"]:
        raise ValueError("预览与验收记录不一致")
    products = state.get("products", {})
    if not products or state["step"] != "exported" or report.get("passed") is not True:
        raise ValueError("没有完整的已导出记录")
    for name, value in products.items():
        p = Path(name).resolve()
        if p.parent != root / "exports" or digest(p) != value:
            raise ValueError("成品不在当前订单或内容变动")
    checks = report["checks"]
    if any(checks.get(k) is not True for k in "legend extent labels title scale north".split()):
        raise ValueError("六项检查不完整")
    ds = report.get("diagnostics", [])
    if isinstance(ds, dict):
        ds = [ds]
    return dict(previews=[p.name for p in sorted((root/"previews").glob("*.png"))],
                reviewed=preview.name, products=len(products), note=report.get("note"),
                diagnostics=[(d.get("dpi"), l.get("name"), l.get("placed"), l.get("unplaced"))
                             for d in ds if isinstance(d, dict) for l in d.get("layers", [])],
                feedback="待核实，技术验收不代表用户认可风格")



def record_review(folder):
    """One generated evidence record per approved preview; feedback never overwritten."""
    import os, tempfile
    root = Path(folder).resolve()
    info = reflect(root)
    def read(name):
        return json.loads((root / name).read_text(encoding="utf-8-sig"))
    state = read("task_state.json")
    spec = read("specification.yaml")
    log = read("processing_log.json")
    key = state["preview_hash"][:16]
    out = root / f"retrospective-{key}.md"
    lines = ["# 制图复盘 · "+str(spec.get("title",root.name)), "",
             "## 自动取证（本页由系统生成；反馈另存）",
             f"- 目标投影：EPSG:{spec.get('target_epsg','待核实')}",
             "- 设计说明："+str(spec.get("styles","未登记")),
             "- 通过预览："+info["reviewed"],
             "- 留存预览："+ "、".join(info["previews"]),
             "- 成品："+ "、".join(Path(x).name for x in state["products"]),
             "- 六项视觉检查通过。记录："+str(info["note"]),
             "- 历次拦截或复核未过次数："+str(sum(x["step"]=="blocked" for x in log)),
             "", "## 注记诊断（DPI / 图层 / 已放置 / 未放置）"]
    lines.extend("- "+" / ".join(map(str,x)) for x in info["diagnostics"])
    if not info["diagnostics"]:
        lines.append("无分层计数，见 quality_report.json，不推断零冲突。")
    lines += ["", "## 经验登记", "技术通过不代表客户认可。对比预览后另存 feedback-vN.md，记录具体调整、适用条件、用户原意与候选规则；无反馈标待定。"]
    with tempfile.NamedTemporaryFile("w",encoding="utf8",dir=root,delete=False) as f:
        f.write("\n".join(lines)+"\n")
    os.replace(f.name,out)
    return out
