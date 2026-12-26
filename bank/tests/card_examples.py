from copy import deepcopy

NUMBER_CARD = {
    "kind": "number",
    "content": {
        "version": 1,
        "statement": [
            {"type": "text", "value": "Вычислите значение выражения."},
            {"type": "latex", "value": "\\frac{3}{4}-\\frac{1}{4}", "display": True},
        ],
        "hint": [{"type": "text", "value": "У дробей уже одинаковые знаменатели."}],
        "solution": [
            {
                "type": "latex",
                "value": "\\frac{3}{4}-\\frac{1}{4}=\\frac{2}{4}=\\frac{1}{2}=0{,}5",
                "display": True,
            }
        ],
    },
    "key": "0,5",
}

CHOICE_CARD = {
    "kind": "choice",
    "content": {
        "version": 1,
        "statement": [
            {"type": "text", "value": "Выберите график функции "},
            {"type": "latex", "value": "y=x^2", "display": False},
            {"type": "text", "value": "."},
        ],
        "options": [
            {
                "id": "opt_a",
                "blocks": [
                    {"type": "text", "value": "График 1"},
                    {
                        "type": "image",
                        "slot": "graph_a",
                        "alt": "Прямая, проходящая через начало координат",
                    },
                ],
            },
            {
                "id": "opt_b",
                "blocks": [
                    {"type": "text", "value": "График 2"},
                    {
                        "type": "image",
                        "slot": "graph_b",
                        "alt": "Парабола с вершиной в начале координат и ветвями вверх",
                    },
                ],
            },
            {
                "id": "opt_c",
                "blocks": [
                    {"type": "text", "value": "График 3"},
                    {
                        "type": "image",
                        "slot": "graph_c",
                        "alt": "Парабола с вершиной в начале координат и ветвями вниз",
                    },
                ],
            },
        ],
        "hint": [
            {"type": "text", "value": "Определите направление ветвей параболы."}
        ],
        "solution": [
            {
                "type": "text",
                "value": "Коэффициент при квадрате переменной положительный.",
            },
            {"type": "latex", "value": "a=1>0", "display": True},
            {
                "type": "image",
                "slot": "solution_graph",
                "alt": "График функции y равно x в квадрате",
            },
        ],
    },
    "key": "opt_b",
}

MATCHING_CARD = {
    "kind": "matching",
    "content": {
        "version": 1,
        "statement": [
            {
                "type": "text",
                "value": "Установите соответствие между выражениями и их значениями.",
            }
        ],
        "elements": [
            {
                "id": "elem_a",
                "blocks": [{"type": "latex", "value": "\\sqrt{9}", "display": False}],
                "allowed": ["val_1", "val_2", "val_3"],
            },
            {
                "id": "elem_b",
                "blocks": [{"type": "latex", "value": "\\sqrt{25}", "display": False}],
                "allowed": ["val_1", "val_2", "val_3"],
            },
            {
                "id": "elem_c",
                "blocks": [{"type": "latex", "value": "\\sqrt{16}", "display": False}],
                "allowed": ["val_1", "val_2", "val_3"],
            },
        ],
        "options": [
            {"id": "val_1", "blocks": [{"type": "latex", "value": "4", "display": False}]},
            {"id": "val_2", "blocks": [{"type": "latex", "value": "3", "display": False}]},
            {"id": "val_3", "blocks": [{"type": "latex", "value": "5", "display": False}]},
        ],
        "hint": [
            {
                "type": "text",
                "value": "Арифметический квадратный корень неотрицателен.",
            }
        ],
        "solution": [
            {
                "type": "latex",
                "value": "\\sqrt{9}=3,\\quad \\sqrt{25}=5,\\quad \\sqrt{16}=4",
                "display": True,
            }
        ],
    },
    "key": {"elem_a": "val_2", "elem_b": "val_3", "elem_c": "val_1"},
}

EXTENDED_CARD = {
    "kind": "extended",
    "content": {
        "version": 1,
        "has_final_answer": True,
        "statement": [
            {"type": "text", "value": "Дано квадратное уравнение."},
            {"type": "latex", "value": "x^2-5x+6=0", "display": True},
            {
                "type": "text",
                "value": "а) Найдите корни уравнения.\nб) Найдите сумму квадратов его корней.",
            },
        ],
        "options": [
            {
                "id": "combo_a",
                "blocks": [
                    {"type": "text", "value": "а) "},
                    {"type": "latex", "value": "2;\\ 3", "display": False},
                    {"type": "text", "value": "; б) "},
                    {"type": "latex", "value": "13", "display": False},
                ],
            },
            {
                "id": "combo_b",
                "blocks": [
                    {"type": "text", "value": "а) "},
                    {"type": "latex", "value": "2;\\ 3", "display": False},
                    {"type": "text", "value": "; б) "},
                    {"type": "latex", "value": "25", "display": False},
                ],
            },
            {
                "id": "combo_c",
                "blocks": [
                    {"type": "text", "value": "а) "},
                    {"type": "latex", "value": "-2;\\ -3", "display": False},
                    {"type": "text", "value": "; б) "},
                    {"type": "latex", "value": "13", "display": False},
                ],
            },
        ],
        "hint": [
            {"type": "text", "value": "Разложите квадратный трёхчлен на множители."}
        ],
        "criteria": [
            {
                "type": "text",
                "value": "1 балл — правильно найдены оба корня с обоснованием.\n"
                "1 балл — правильно вычислена сумма квадратов корней.",
            }
        ],
        "solution": [
            {"type": "latex", "value": "(x-2)(x-3)=0", "display": True},
            {"type": "latex", "value": "x_1=2,\\quad x_2=3", "display": True},
            {"type": "latex", "value": "x_1^2+x_2^2=2^2+3^2=13", "display": True},
        ],
    },
    "key": "combo_a",
}

PROOF_CARD = {
    "kind": "extended",
    "content": {
        "version": 1,
        "has_final_answer": False,
        "statement": [
            {"type": "text", "value": "В равнобедренном треугольнике "},
            {"type": "latex", "value": "ABC", "display": False},
            {"type": "text", "value": " с основанием BC проведена медиана AM."},
            {
                "type": "image",
                "slot": "triangle_abc",
                "alt": "Равнобедренный треугольник ABC с медианой AM",
            },
            {"type": "text", "value": "Докажите, что медиана AM является высотой."},
        ],
        "hint": [
            {"type": "text", "value": "Рассмотрите треугольники ABM и ACM."},
            {
                "type": "image",
                "slot": "hint_triangles",
                "alt": "Треугольники ABM и ACM выделены разными цветами",
            },
        ],
        "criteria": [
            {
                "type": "text",
                "value": "1 балл — обосновано равенство треугольников ABM и ACM.\n"
                "1 балл — доказана перпендикулярность AM и BC.",
            }
        ],
        "solution": [
            {
                "type": "text",
                "value": "Поскольку AM — медиана, BM = MC. Кроме того, AB = AC, а AM — общая сторона.",
            },
            {"type": "latex", "value": "\\triangle ABM\\cong\\triangle ACM", "display": True},
            {
                "type": "text",
                "value": "Следовательно, углы AMB и AMC равны. Они смежные, поэтому каждый из них равен 90 градусам.",
            },
            {"type": "latex", "value": "AM\\perp BC", "display": True},
        ],
    },
    "key": None,
}

ALL_CARDS = (NUMBER_CARD, CHOICE_CARD, MATCHING_CARD, EXTENDED_CARD, PROOF_CARD)


def card_copy(card):
    return deepcopy(card)
