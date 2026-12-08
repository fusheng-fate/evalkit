"""测试用样例文件。刻意做脏：两行表头、纵向合并、单元格里有竖线、空单元格。"""

from __future__ import annotations

from io import BytesIO


def xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "退款规则"

    ws["A1"] = "基础信息"
    ws.merge_cells("A1:B1")
    ws["C1"] = "退款规则"
    ws.merge_cells("C1:D1")
    ws["E1"] = "时效"
    for col, name in zip("ABCDE", ["业务线", "场景", "处理方式", "责任方", "期限(天)"], strict=True):
        ws[f"{col}2"] = name

    ws["A3"] = "电商"
    ws.merge_cells("A3:A5")
    ws["B3"], ws["C3"], ws["D3"], ws["E3"] = "无理由退货", "全额退款", "商家", 7
    ws["B4"], ws["C4"] = "生鲜类", "不支持"
    ws["B5"], ws["C5"], ws["D5"], ws["E5"] = "大件家电", "需人工审核|48小时", "平台", 15
    ws["A6"], ws["B6"], ws["C6"], ws["D6"], ws["E6"] = "金融", "误扣费", "3个工作日退还", "平台", 3

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def wide_xlsx_bytes(cols: int = 12) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "宽表"
    for j in range(cols):
        ws.cell(row=1, column=j + 1, value=f"字段{j + 1}")
    for j in range(cols):
        ws.cell(row=2, column=j + 1, value=f"值{j + 1}")
    ws.cell(row=3, column=1, value="第二行A")

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def txt_bytes() -> bytes:
    return (
        "第一章 适用范围\n\n"
        "本规则适用于电商平台的全部退款场景。\n"
        "涉及生鲜类商品时，不支持七天无理由退货。\n\n"
        "第二章 时效\n\n"
        "普通商品签收后七日内可申请无理由退货。\n"
        "大件家电需人工审核，审核时限为四十八小时。\n"
    ).encode("utf-8")
