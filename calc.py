"""The safe calculator. It reads arithmetic only: numbers and + - * / % **, never code."""

import ast
import operator
import re

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_eval(node):
    if isinstance(node, ast.Expression):
        return safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        left, right = safe_eval(node.left), safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("exponent too large")
        return OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](safe_eval(node.operand))
    raise ValueError("unsupported expression")


def calculate(expression: str):
    return safe_eval(ast.parse(expression.strip(), mode="eval"))


def expression_in_words(expression: str) -> str:
    text = expression.replace("**", " to the power of ")
    text = text.replace("*", " times ")
    text = text.replace("/", " divided by ")
    text = text.replace("+", " plus ")
    text = text.replace("-", " minus ")
    text = text.replace("%", " modulo ")
    return re.sub(r"\s+", " ", text).strip()


def number_in_words(value) -> str:
    if isinstance(value, float):
        value = round(value, 4)
        if value == int(value):
            value = int(value)
    return f"{value:,}"


