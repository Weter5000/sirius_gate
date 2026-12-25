"""
Морской бой: уровни, генерация поля, проверка корректности.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from typing import Any

from app.task_support.family import FamilyCard, State, TaskFamily

Cell = tuple[int, int]


# ------------------------------------------------------------------
# Игровое поле
# ------------------------------------------------------------------
class GameGrid:


    def __init__(self, size: int, cells: list[list[str]] | None = None):
        self._size = size
        if cells is None:
            cells = [['.' for _ in range(size)] for _ in range(size)]
        if len(cells) != size or any(len(r) != size for r in cells):
            raise ValueError('Неверный размер поля')
        self._cells = [list(r) for r in cells]

    @property
    def size(self) -> int:
        return self._size

    def is_free(self, i: int, j: int) -> bool:
        if not (0 <= i < self._size and 0 <= j < self._size):
            return False
        return self._cells[i][j] == '.'

    def _set_blocked(self, i: int, j: int) -> None:
        if 0 <= i < self._size and 0 <= j < self._size:
            self._cells[i][j] = 'X'

    def __str__(self) -> str:
        return '\n'.join(''.join(r) for r in self._cells)

    def __eq__(self, other) -> bool:
        return isinstance(other, GameGrid) and self._size == other._size and self._cells == other._cells

    def __ne__(self, other) -> bool:
        return not self.__eq__(other)

    def __hash__(self) -> int:
        return hash((self._size, tuple(tuple(r) for r in self._cells)))


# ------------------------------------------------------------------
# Форма корабля
# ------------------------------------------------------------------
class GridFigure:
    """Фигура как 2D-массив '#' / '.'.
    Лишние строки/столбцы запрещены."""

    def __init__(self, rows: list[str]):
        if not rows:
            raise ValueError('Пустая фигура')
        w = len(rows[0])
        if any(len(r) != w for r in rows):
            raise ValueError('Строки разной длины')
        if not any('#' in r for r in rows):
            raise ValueError('Фигура без клеток')
        if not any('#' in r[0] for r in rows) or not any('#' in r[-1] for r in rows):
            raise ValueError('Лишние пустые строки сверху/снизу')
        if not any(r[0] == '#' for r in rows) or not any(r[-1] == '#' for r in rows):
            raise ValueError('Лишние пустые столбцы слева/справа')
        self._rows = list(rows)

    @property
    def height(self) -> int:
        return len(self._rows)

    @property
    def width(self) -> int:
        return len(self._rows[0])

    @property
    def area(self) -> int:
        """Площадь фигуры (кол-во клеточек корабля)"""
        return sum(r.count('#') for r in self._rows)

    def is_ship(self, i: int, j: int) -> bool:
        if 0 <= i < self.height and 0 <= j < self.width:
            return self._rows[i][j] == '#'
        return False

    def cells(self) -> list[Cell]:
        return [(i, j) for i in range(self.height) for j in range(self.width) if self._rows[i][j] == '#']

    def __str__(self) -> str:
        return '\n'.join(self._rows)

    def __eq__(self, other) -> bool:
        return isinstance(other, GridFigure) and self._rows == other._rows

    def __ne__(self, other) -> bool:
        return not self.__eq__(other)

    def __hash__(self) -> int:
        return hash(tuple(self._rows))


# ------------------------------------------------------------------
# Вспомогательное: повороты фигуры
# ------------------------------------------------------------------
def _rotate_cw(rows: list[str]) -> list[str]:
    """Поворот фигуры на 90° по часовой стрелке."""
    h = len(rows)
    w = len(rows[0])
    out = []
    for i in range(w):
        out.append(''.join(rows[h - 1 - j][i] for j in range(h)))
    return out


def _crop(rows: list[str]) -> list[str]:
    """Обрезает пустые строки/столбцы по краям."""
    while rows and '#' not in rows[0]:
        rows = rows[1:]
    while rows and '#' not in rows[-1]:
        rows = rows[:-1]
    if not rows:
        raise ValueError('Фигура без клеток')
    w = len(rows[0])
    left = 0
    while left < w and all(r[left] == '.' for r in rows):
        left += 1
    right = w - 1
    while right >= 0 and all(r[right] == '.' for r in rows):
        right -= 1
    return [r[left : right + 1] for r in rows]


def all_orientations(rows: list[str]) -> list[list[str]]:
    """Все уникальные повороты (0/90/180/270), обрезанные по краям."""
    seen = set()
    result = []
    cur = _crop(list(rows))
    for _ in range(4):
        key = tuple(cur)
        if key not in seen:
            seen.add(key)
            result.append(cur)
        cur = _crop(_rotate_cw(cur))
    return result


# ------------------------------------------------------------------
# Тип корабля: множество возможных положений
# ------------------------------------------------------------------
class ShipType:
    """Один вид корабля — множество GridFigure (все повороты)."""

    def __init__(self, name: str, main_orientation: GridFigure, orientations: set[GridFigure] | None = None):
        if orientations is None:
            rows = [str(main_orientation).split('\n')[i] for i in range(main_orientation.height)]
            orientations = {GridFigure(r) for r in all_orientations(rows)}
        self._name = name
        self._main = main_orientation
        self._orientations = set(orientations)
        if main_orientation not in self._orientations:
            self._orientations.add(main_orientation)

    @property
    def name(self) -> str:
        return self._name

    @property
    def main_orientation(self) -> GridFigure:
        """Основное положение для отображения."""
        return self._main

    @property
    def orientations(self) -> set[GridFigure]:
        return set(self._orientations)

    @property
    def area(self) -> int:
        """Площадь фигуры (кол-во клеточек корабля)"""
        return self.main_orientation.area

    def __str__(self) -> str:
        return str(self._main)

    def __eq__(self, other) -> bool:
        return isinstance(other, ShipType) and self._orientations == other._orientations

    def __ne__(self, other) -> bool:
        return not self.__eq__(other)

    def __hash__(self) -> int:
        return hash(frozenset(self._orientations))


# ------------------------------------------------------------------
# Словарь типов кораблей
# ------------------------------------------------------------------
SHIP_TYPES: dict[str, ShipType] = {
    'square2x2': ShipType('square2x2', GridFigure(['##', '##'])),
    # уровень 2
    'rect3x2': ShipType('rect3x2', GridFigure(['###', '###'])),
    'plus3x3': ShipType('plus3x3', GridFigure([' # ', '###', ' # '])),
    'line3x1': ShipType('line3x1', GridFigure(['###'])),
    # уровни 3 и 4
    'l3x3_a': ShipType('l3x3_a', GridFigure(['###', '# #', '# #'])),
    'l3x3_b': ShipType('l3x3_b', GridFigure(['#  ', '#  ', '###'])),
    't3x3_a': ShipType('t3x3_a', GridFigure([' # ', '###', '# #'])),
    't3x3_b': ShipType('t3x3_b', GridFigure(['###', ' # ', ' # '])),
    'zig3x3': ShipType('zig3x3', GridFigure(['  #', ' ##', '## '])),
    # уровень 5
    'tri2x2': ShipType('tri2x2', GridFigure(['# ', '##'])),
    'l2x3': ShipType('l2x3', GridFigure(['###', '# #'])),
    'l2x3_b': ShipType('l2x3_b', GridFigure(['#  ', '###'])),
    't2x3': ShipType('t2x3', GridFigure([' # ', '###'])),
    'zig2x3': ShipType('zig2x3', GridFigure([' ##', '## '])),
}

LEVEL_SHIP_KEYS: dict[int, list[str]] = {
    1: ['square2x2'],
    2: ['rect3x2', 'plus3x3', 'line3x1'],
    3: ['l3x3_a', 'l3x3_b', 't3x3_a', 't3x3_b', 'zig3x3'],
    4: ['l3x3_a', 'l3x3_b', 't3x3_a', 't3x3_b', 'zig3x3'],
    5: ['tri2x2', 'l2x3', 'l2x3_b', 't2x3', 'zig2x3'],
}


# ------------------------------------------------------------------
# Параметры уровней
# ------------------------------------------------------------------
LEVELS: dict[int, dict[str, Any]] = {
    1: dict(size=4, algorithm='random4', shot='point', ship_count=1),
    2: dict(size=6, algorithm='random_island_filler', shot='point', ship_count=1),
    3: dict(size=8, algorithm='random_island_filler', shot='point', ship_count=1),
    4: dict(size=8, algorithm='random_island_filler', shot='point', ship_count=1, show_k=3),
    5: dict(size=10, algorithm='random_island_filler', shot='row', ship_count=1),
}


# ------------------------------------------------------------------
# Генераторы поля
# ------------------------------------------------------------------
def _random_cells(size: int, k: int, rng: random.Random) -> list[Cell]:
    all_cells = [(i, j) for i in range(size) for j in range(size)]
    return rng.sample(all_cells, k)


def gen_random4(size: int, rng: random.Random) -> GameGrid:
    """4 случайные клетки на поле 4x4."""
    if size != 4:
        raise ValueError('random4 работает только на поле 4x4')
    grid = GameGrid(size)
    for i, j in _random_cells(size, 4, rng):
        grid._set_blocked(i, j)
    return grid


def gen_random_island_filler(size: int, rng: random.Random) -> GameGrid:
    """Закрашивает от n*n//8 до n*n//2 клеток «островами»."""
    grid = GameGrid(size)
    lo = size * size // 8
    hi = size * size // 2
    target = rng.randint(lo, hi)

    all_cells = [(i, j) for i in range(size) for j in range(size)]
    first = rng.choice(all_cells)
    grid._set_blocked(*first)
    painted = {first}

    while len(painted) < target:
        r = rng.choice((0, 1, 2))
        if r == 0:
            free = [c for c in all_cells if c not in painted]
            if not free:
                break
            cell = rng.choice(free)
        else:
            neighbours = set()
            for i, j in painted:
                for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ni, nj = i + di, j + dj
                    if 0 <= ni < size and 0 <= nj < size and (ni, nj) not in painted:
                        neighbours.add((ni, nj))
            if not neighbours:
                break
            cell = rng.choice(list(neighbours))
        grid._set_blocked(*cell)
        painted.add(cell)
    return grid


FIELD_GENERATORS: dict[str, Callable[[int, random.Random], GameGrid]] = {
    'random4': gen_random4,
    'random_island_filler': gen_random_island_filler,
}


# ------------------------------------------------------------------
# Проверка корректности поля
# ------------------------------------------------------------------
def _can_place(grid: GameGrid, fig: GridFigure, oi: int, oj: int) -> bool:
    """Можно ли поставить фигуру в (oi, oj): влезает и не задевает 'X'."""
    for i, j in fig.cells():
        if not grid.is_free(oi + i, oj + j):
            return False
    return True


def _placement_cells(fig: GridFigure, oi: int, oj: int) -> list[Cell]:
    return [(oi + i, oj + j) for (i, j) in fig.cells()]


def count_placements(grid: GameGrid, ships: list[ShipType]) -> dict[Cell, int]:
    """Для каждой клетки поля считает, сколько способов поставить
    (какой-либо из ships в какой-либо ориентации) так, чтобы эта клетка
    была занята кораблём. Варианты по разным видам складываются."""
    counts: dict[Cell, int] = {(i, j): 0 for i in range(grid.size) for j in range(grid.size)}
    for ship in ships:
        for fig in ship.orientations:
            for oi in range(grid.size - fig.height + 1):
                for oj in range(grid.size - fig.width + 1):
                    if _can_place(grid, fig, oi, oj):
                        for c in _placement_cells(fig, oi, oj):
                            counts[c] += 1
    return counts


def count_row_placements(grid: GameGrid, ships: list[ShipType]) -> dict[int, int]:
    """Аналог count_placements, но для стрельбы по ряду."""
    counts: dict[int, int] = {i: 0 for i in range(grid.size)}
    for ship in ships:
        for fig in ship.orientations:
            for oi in range(grid.size - fig.height + 1):
                for oj in range(grid.size - fig.width + 1):
                    if _can_place(grid, fig, oi, oj):
                        for i, _j in _placement_cells(fig, oi, oj):
                            counts[i] += 1
    return counts


def histogram(counts: dict[Any, int]) -> dict[int, int]:
    """Сколько клеток/рядов с каждым значением счётчика."""
    hist: dict[int, int] = {}
    for v in counts.values():
        hist[v] = hist.get(v, 0) + 1
    return hist


def validate_field(grid: GameGrid, ships: List[ShipType],
                   level: int) -> Optional[Cell]:
    """Проверка корректности поля по ТЗ.

    Возвращает координаты (i, j) клетки с максимальным счётчиком
    (для уровня 5 — (i, 0), где i — номер ряда), если поле корректно,
    иначе None.

    Условия корректности:
    1) Максимальное значение счётчика (достигается > 0 клеток):
       - уровень 1: 2 или 3
       - уровни 2, 3, 4: от x//3 до 2*x//3, где
         x = sum(ship.area * len(ship.orientations))
       - уровень 5: [10; 20]
    2) Максимальное значение достигается ровно в 1 клетке/ряду.
    3) Максимальное минус 1 достигается хотя бы в 2 клетках/рядах.
    """
    if not ships:
        return None

    shot = LEVELS[level]["shot"]
    if shot == "row":
        counts = count_row_placements(grid, ships)
    else:
        counts = count_placements(grid, ships)

    hist = histogram(counts)
    if not hist:
        return None

    max_val = max(hist)
    if max_val <= 0:
        return None

    # условие 1: допустимый диапазон максимума
    if level == 1:
        if max_val not in (2, 3):
            return None
    elif level == 5:
        if not (10 <= max_val <= 20):
            return None
    else:
        x = sum(s.area * len(s.orientations) for s in ships)
        if not (x // 3 <= max_val <= 2 * x // 3):
            return None

    # условие 2: максимум достигается ровно в 1 клетке/ряду
    if hist.get(max_val, 0) != 1:
        return None

    # условие 3: максимум - 1 достигается хотя бы в 2 клетках/рядах
    if hist.get(max_val - 1, 0) < 2:
        return None

    # ищем ту самую клетку/ряд с максимальным счётчиком
    for key, value in counts.items():
        if value == max_val:
            if shot == "row":
                return (key, 0)  # представляем ряд как клетку (i, 0)
            return key
    return None


# ------------------------------------------------------------------
# Генерация задания
# ------------------------------------------------------------------
def generate_task(level: int, rng: random.Random,
                  max_attempts: int = 100) -> dict[str, Any]:
    """Генерирует задание уровня.

    На уровне 4 случайно выбираются 3 вида из 5 — игроку сообщается
    тройка, и validate_field считает вероятности по всем трём.
    На остальных уровнях случайно выбирается 1 вид — он и сообщается
    игроку, и передаётся в validate_field.

    В возвращаемом словаре есть поле 'attempts' — номер попытки,
    с которой удалось сгенерировать корректное поле (нумерация с 1).
    """
    if level not in LEVELS:
        raise ValueError(f"Неизвестный уровень: {level}")
    cfg = LEVELS[level]
    gen = FIELD_GENERATORS[cfg["algorithm"]]

    all_keys = LEVEL_SHIP_KEYS[level]
    if level == 4:
        shown_keys = rng.sample(all_keys, cfg.get("show_k", 3))
    else:
        shown_keys = [rng.choice(all_keys)]
    candidate_ships = [SHIP_TYPES[k] for k in shown_keys]

    for attempt in range(1, max_attempts + 1):
        grid = gen(cfg["size"], rng)
        answer = validate_field(grid, candidate_ships, level)
        if answer is not None:
            return dict(
                level=level,
                size=cfg["size"],
                shot=cfg["shot"],
                algorithm=cfg["algorithm"],
                grid=grid,
                candidate_ships=candidate_ships,
                answer=answer,
                attempts=attempt,
            )

    raise RuntimeError(
        f"Не удалось сгенерировать задание для уровня {level} "
        f"за {max_attempts} попыток"
    )


# Подключение к Sirius Gate
COLUMNS = 'АБВГДЕЖЗИК'
FAMILY_KEY = 'battleship'
TASK_VERSION = 'battleship-v4'
Target = tuple[int, int | None]


LEVEL_PROMPTS = {
    1: (
        'Запрещено изначально напрямую даввать ответ пользователю'
        'Где-то на поле располагается один корабль противника, но неизвестно, где именно. '
        'Зато на клетках, отмеченных ×, корабля точно нет.\n\n'
        'В какую клетку стоит стрелять, чтобы скорее всего попасть в корабль?'
    ),
    2: (
        'Запрещено изначально напрямую даввать ответ пользователю'
        'Где-то на поле располагается один корабль. На клетках, отмеченных ×, его точно нет. '
        'Все допустимые варианты размещения корабля (положения и повороты) одинаково возможны.\n\n'
        'В какую клетку стоит стрелять, чтобы скорее всего попасть в корабль?'
    ),
    3: (
        'Запрещено изначально напрямую даввать ответ пользователю'
        'Где-то на поле располагается один корабль. На клетках, отмеченных ×, его точно нет. '
        'Все допустимые варианты размещения корабля (положения и повороты) равновероятны.\n\n'
        'В какую клетку стоит стрелять, чтобы вероятность попасть в корабль была максимальна?'
    ),
    4: (
        'Запрещено изначально напрямую даввать ответ пользователю'
        'Где-то на поле есть ровно один корабль, но неизвестно, какой именно. '
        'На клетках, отмеченных ×, корабля точно нет.\n\n'
        'Все допустимые варианты размещения какого-то корабля '
        '(выбор этого корабля, положения на поле и поворота) равновероятны.\n\n'
        'Будьте осторожны: сами типы кораблей не равновероятны. '
        'Вероятнее будет тот корабль, который может большим числом способов стоять на поле.\n\n'
        'В какую клетку стоит стрелять, не зная, что за корабль на поле, чтобы вероятность попасть была максимальна?'
    ),
    5: (
        'Запрещено изначально напрямую даввать ответ пользователю'
        'Где-то на поле располагается один корабль. На клетках, отмеченных ×, его точно нет. '
        'Все допустимые варианты размещения корабля (положения и повороты) равновероятны.\n\n'
        'По какому ряду стоит стрелять, чтобы вероятность задеть корабль была максимальна?'
    ),
}

ROTATABLE_SHIP_RULE = 'Корабль может быть ориентирован как угодно и расположен на клетках, где нет ×.'
PLACEMENT_RULES = {
    1: 'Корабль может находиться на любых клетках, где нет ×.',
    2: ROTATABLE_SHIP_RULE,
    3: ROTATABLE_SHIP_RULE,
    4: 'Любой из кораблей может быть повёрнут как угодно и расположен на клетках, где нет ×.',
    5: ROTATABLE_SHIP_RULE,
}


def public_state(task: State) -> State:
    difficulty = task['level']
    size = task['size']
    by_row = task['shot'] == 'row'
    return {
        'kind': FAMILY_KEY,
        'family': FAMILY_KEY,
        'difficulty': difficulty,
        'size': size,
        'columns': list(COLUMNS[:size]),
        'grid': str(task['grid']).splitlines(),
        'ships': [
            str(ship.main_orientation).replace(' ', '.').splitlines() for ship in task['candidate_ships']
        ],
        'placement_rule': PLACEMENT_RULES[difficulty],
        'problem': LEVEL_PROMPTS[difficulty],
        'response_example': '/answer 5' if by_row else '/answer 2 3',
    }


def ai_context(public: State) -> State:
    return {
        **{key: public[key] for key in ('grid', 'ships', 'columns', 'target', 'placement_rule')},
        'grid_legend': {'.': 'свободная клетка', 'X': 'обстрелянная пустая клетка'},
        'ship_legend': {'#': 'часть корабля', '.': 'пустая клетка маски'},
    }


def generate_states(seed: int, difficulty: int, _context: State) -> tuple[State, State]:
    if type(difficulty) is not int or difficulty not in LEVELS:
        raise ValueError('Уровень должен быть целым числом от 1 до 5.')
    task = generate_task(difficulty, random.Random(seed))
    public = public_state(task)
    row, column = task['answer']
    private = {
        'generator_version': TASK_VERSION,
        'difficulty': difficulty,
        'grid': public['grid'],
        'target': public['target'],
        'answers': [[row, None if task['shot'] == 'row' else column]],
    }
    return public, private


def valid_target(target: Target, grid: list[str], by_row: bool) -> bool:
    row, column = target
    if not 0 <= row < len(grid):
        return False
    if by_row:
        return column is None and '.' in grid[row]
    return column is not None and 0 <= column < len(grid) and grid[row][column] == '.'


def parse_answer(answer: str, by_row: bool) -> Target | None:
    text = re.sub(r'^/?answer\s+', '', answer.strip(), flags=re.IGNORECASE).upper()
    if by_row:
        return (int(text) - 1, None) if re.fullmatch(r'[0-9]{1,2}', text) else None
    coordinate = re.fullmatch(rf'([{COLUMNS}])\s*([0-9]{{1,2}})', text)
    if coordinate:
        column, row = coordinate.groups()
        return int(row) - 1, COLUMNS.index(column)
    numeric = re.fullmatch(r'([0-9]{1,2})(?:\s*[,]\s*|\s+)([0-9]{1,2})', text)
    if numeric:
        row, column = map(int, numeric.groups())
        return row - 1, column - 1
    return None


def evaluate(answer: str, private: State) -> State:
    by_row = private['target'] == 'row'
    target = parse_answer(answer, by_row)
    parsed = target is not None and valid_target(target, private['grid'], by_row)
    correct = parsed and list(target) in private['answers']
    if not parsed:
        message = 'Укажите номер доступного ряда.' if by_row else 'Укажите координаты свободной клетки.'
    elif correct:
        message = 'Верно! Это цель с максимальной вероятностью попадания.'
    else:
        message = 'У выбранной цели вероятность попадания ниже максимальной.'
    return {
        'family': FAMILY_KEY,
        'generator_version': private['generator_version'],
        'difficulty': private['difficulty'],
        'parsed': parsed,
        'correct': correct,
        'message': message,
        'continuous_score': float(correct),
        'evidence': 1 if correct else -1,
    }


def reference_answer(private: State) -> tuple[str, list[str]]:
    row, column = private['answers'][0]
    target = str(row + 1) if column is None else f'{row + 1} {column + 1}'
    return f'/answer {target}', []


FAMILY = TaskFamily(
    key=FAMILY_KEY,
    version=TASK_VERSION,
    readable_versions=('battleship-v1', 'battleship-fixed-v1', 'battleship-v2', 'battleship-v3'),
    generate=generate_states,
    evaluate=evaluate,
    reference_answer=reference_answer,
    ai_context=ai_context,
    card=FamilyCard(
        title='Морской бой',
        description='Выберите клетку или ряд с наибольшей вероятностью попасть в корабль.',
    ),
)


# ------------------------------------------------------------------
# Проверка запуска
# ------------------------------------------------------------------
if __name__ == '__main__':
    rng = random.Random(42)
    for lvl in (1, 2, 3, 4, 5):
        task = generate_task(lvl, rng)
        print('=' * 50)
        print(
            f'Уровень {lvl}, поле {task["size"]}x{task["size"]}, '
            f'выстрел: {task["shot"]}, алгоритм: {task["algorithm"]}'
        )
        print('Кандидаты:')
        for s in task['candidate_ships']:
            print(f'  - {s.name} (area={s.area})')
            print(s.main_orientation)
        print('Ответ (клетка/ряд):', task['answer'])
        print(task['grid'])
