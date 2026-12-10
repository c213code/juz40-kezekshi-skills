"""Безопасное вычисление условий исходов сценариев.

Текст условия приходит из файлов репозитория, но считается недоверенным:
`eval`/`exec` не используются, выражение разбирается через `ast` и
проверяется по белому списку типов узлов.

Разрешено: `otherwise`; `and`, `or`, `not`; `== != < <= > >= in not in`;
константы, списки и кортежи констант; функции `rows(alias)`,
`first(alias).поле`, `count(alias, "поле", значение)`,
`any_row(alias, "поле", значение)`.
"""
import ast
import operator

OTHERWISE = "otherwise"
_SCALARS = (str, int, float, bool, type(None))
# имя функции -> число аргументов
_FUNCS = {"rows": 1, "first": 1, "count": 3, "any_row": 3}
_CMP = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne,
    ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}


class ConditionError(Exception):
    """Условие запрещено, неверно записано или не вычисляется на данных."""


def _parse(expr: str) -> ast.Expression:
    try:
        return ast.parse(expr.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise ConditionError(f"не разобрать условие «{expr}»: {e}") from e


def _problems(node: ast.AST, aliases: set[str], out: list[str], in_attr: bool = False) -> None:
    """Обходит дерево по белому списку, дописывает проблемы в `out`."""
    if isinstance(node, ast.Expression):
        _problems(node.body, aliases, out)
    elif isinstance(node, ast.BoolOp):  # and / or
        for v in node.values:
            _problems(v, aliases, out)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        _problems(node.operand, aliases, out)
    elif isinstance(node, ast.Compare):
        for op in node.ops:
            if type(op) not in _CMP:
                out.append(f"запрещённое сравнение: {type(op).__name__}")
        for part in [node.left, *node.comparators]:
            _problems(part, aliases, out)
    elif isinstance(node, ast.Constant):
        if not isinstance(node.value, _SCALARS):
            out.append(f"запрещённая константа: {node.value!r}")
    elif isinstance(node, (ast.List, ast.Tuple)):
        for el in node.elts:
            if not isinstance(el, ast.Constant):
                out.append("в списке и кортеже разрешены только константы")
            else:
                _problems(el, aliases, out)
    elif isinstance(node, ast.Name):
        if node.id != OTHERWISE:
            out.append(f"имя вне аргумента функции: {node.id}")
    elif isinstance(node, ast.Attribute):
        ok_value = (isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == "first")
        if not ok_value:
            out.append("поле можно брать только у first(alias)")
        elif node.attr.startswith("_"):
            out.append(f"запрещённое поле: {node.attr}")
        if ok_value:
            _problems(node.value, aliases, out, in_attr=True)
    elif isinstance(node, ast.Call):
        _call_problems(node, aliases, out, in_attr)
    else:
        out.append(f"запрещённая конструкция: {type(node).__name__}")


def _call_problems(node: ast.Call, aliases: set[str], out: list[str], in_attr: bool) -> None:
    name = node.func.id if isinstance(node.func, ast.Name) else None
    if name not in _FUNCS:
        out.append("неизвестная функция")
        return
    if node.keywords or len(node.args) != _FUNCS[name]:
        out.append(f"{name}: нужно аргументов — {_FUNCS[name]}, без именованных")
        return
    if name == "first" and not in_attr:
        out.append("first(alias) используется только как first(alias).поле")
    alias = node.args[0]
    if not isinstance(alias, ast.Name):
        out.append(f"{name}: первый аргумент — имя результата")
    elif alias.id not in aliases:
        out.append(f"неизвестный результат: {alias.id}")
    if name in ("count", "any_row"):
        field, value = node.args[1], node.args[2]
        if not (isinstance(field, ast.Constant) and isinstance(field.value, str)):
            out.append(f"{name}: поле — строка в кавычках")
        if not (isinstance(value, ast.Constant) and isinstance(value.value, _SCALARS)):
            out.append(f"{name}: значение — константа")


def check_syntax(expr: str, aliases: set[str]) -> list[str]:
    """Проверяет условие без вычисления; возвращает список проблем (пустой — всё в порядке)."""
    try:
        tree = _parse(expr)
    except ConditionError as e:
        return [str(e)]
    out: list[str] = []
    try:
        _problems(tree, aliases, out)
    except RecursionError:
        return ["слишком глубокое выражение"]
    return out


def _eval(node: ast.AST, results: dict[str, list[dict]]):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, results) for e in node.elts]
    if isinstance(node, ast.Name):  # после проверки это только otherwise
        return True
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval(v, results) for v in node.values)
        return any(_eval(v, results) for v in node.values)
    if isinstance(node, ast.UnaryOp):
        return not _eval(node.operand, results)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, results)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, results)
            try:
                if not _CMP[type(op)](left, right):
                    return False
            except TypeError as e:
                raise ConditionError(f"нельзя сравнить {left!r} и {right!r}: {e}") from e
            left = right
        return True
    if isinstance(node, ast.Attribute):
        alias = node.value.args[0].id
        rows = results[alias]
        if not rows:
            raise ConditionError(f"first({alias}): результат пуст, нет первой строки")
        if node.attr not in rows[0]:
            raise ConditionError(f"в результате {alias} нет поля {alias}.{node.attr}")
        return rows[0][node.attr]
    # остался Call
    name = node.func.id
    rows = results[node.args[0].id]
    if name == "rows":
        return len(rows)
    field, value = node.args[1].value, node.args[2].value
    if rows and field not in rows[0]:
        alias = node.args[0].id
        raise ConditionError(f"в результате {alias} нет поля {alias}.{field}")
    matched = sum(1 for r in rows if field in r and r[field] == value)
    return matched if name == "count" else matched > 0


def evaluate(expr: str, results: dict[str, list[dict]]) -> bool | int:
    """Вычисляет условие над результатами шагов (алиас -> список строк)."""
    tree = _parse(expr)
    problems: list[str] = []
    try:
        _problems(tree, set(results), problems)
        if problems:
            raise ConditionError("; ".join(problems))
        return _eval(tree.body, results)
    except RecursionError as e:
        raise ConditionError("слишком глубокое выражение") from e
