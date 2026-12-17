# -*- coding: utf-8 -*-
"""Регистрационный тест frontmatter-а всех SKILL.md коллекции.

Зачем: `description` скилла — единственный текст, по которому агент решает, вызывать
скилл или нет. Если он не парсится строгим YAML-лоадером, скилл просто не загрузится.
Опастность одна и та же во всех скиллах: двойное «`: `» в одной строке. Некавыментированный
plain scalar с `: ` внутри — невалидный YAML (`yaml.safe_load` падает на нём с
`ScannerError: mapping values are not allowed in this context`).

Тест намеренно только на `re`/`os`: PyYAML не зависимость коллекции, поэтому контракт
проверяем текстом — `description` одной строкой в двойных кавычках и без внутренних `"`,
а в значениях скалярных ключей frontmatter нет неэкранированного «`: `» вне кавычек.
Заодно — имя скилла совпадает с именем папки, ключи только разрешённые, тело начинается
заголовком.

Запуск из корня коллекции:
    python -m unittest discover -s sber-api-common/scripts/tests -v
"""

import io
import os
import re
import unittest

# tests -> scripts -> скилл -> корень коллекции
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# разрешённые ключи frontmatter (Agent Skills); прочие — самодеятельность
ALLOWED_KEYS = {"name", "description"}

KEY_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(.*)$")
DESC_RE = re.compile(r'^description:[ \t]+"([^"\n]+)"$')
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
QUOTED_RE = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")


def skill_dirs():
    """Папки скиллов верхнего уровня коллекции (те, что содержат SKILL.md)."""
    out = []
    for entry in sorted(os.listdir(ROOT)):
        path = os.path.join(ROOT, entry)
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, "SKILL.md")):
            out.append(entry)
    return out


def read_lines(folder):
    with io.open(os.path.join(ROOT, folder, "SKILL.md"), "r", encoding="utf-8") as f:
        return f.read().split("\n")


def frontmatter_lines(lines, folder):
    """Строки между первым `---` и следующим `---` (или AssertionError на месте)."""
    assert lines and lines[0].strip() == "---", "%s: файл начинается не с `---`" % folder
    assert len(lines) > 1, "%s: файл короче двух строк" % folder
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    assert end is not None, "%s: frontmatter не закрыт вторым `---`" % folder
    assert end > 1, "%s: пустой frontmatter" % folder
    return lines[1:end], end


def unquoted(value):
    """Значение без кавычек: что осталось — тот plain-текст, его и судим."""
    return QUOTED_RE.sub("", value)


class SkillFrontmatterTests(unittest.TestCase):

    def test_skills_are_discovered(self):
        dirs = skill_dirs()
        self.assertTrue(dirs, "в %s не найдено ни одного SKILL.md" % ROOT)
        for d in dirs:
            self.assertTrue(d.startswith("sber-api-"), "неожиданная папка со SKILL.md: %s" % d)

    def test_description_is_double_quoted_without_inner_quotes(self):
        for folder in skill_dirs():
            fm, _ = frontmatter_lines(read_lines(folder), folder)
            desc = [l for l in fm if l.startswith("description:")]
            self.assertEqual(1, len(desc), "%s: ровно одна строка description" % folder)
            line = desc[0]
            m = DESC_RE.match(line)
            self.assertIsNotNone(
                m,
                "%s: description обязан быть одной строкой в двойных кавычках "
                '(description: "..."), plain-scalar с ": " внутри невалиден YAML: %r'
                % (folder, line[:120]),
            )
            if not m:
                continue
            value = m.group(1)
            self.assertEqual(2, line.count('"'), "%s: внутренние двойные кавычки запрещены" % folder)
            self.assertEqual(value, value.strip(), "%s: пробелы по краям description" % folder)
            self.assertGreaterEqual(len(value), 40, "%s: description слишком короткий" % folder)
            self.assertLessEqual(len(value), 1024, "%s: description длиннее 1024 символов" % folder)
            self.assertNotIn("\r", value, "%s: CR в description" % folder)
            self.assertNotIn("\\", value, "%s: обратный слэш в description" % folder)

    def test_scalar_values_have_no_unquoted_colon_space(self):
        for folder in skill_dirs():
            fm, _ = frontmatter_lines(read_lines(folder), folder)
            keys = []
            for line in fm:
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                m = KEY_LINE_RE.match(line)
                if m:  # «ключ: значение» — сам разделитель не считаем
                    keys.append(m.group(1))
                    rest = unquoted(m.group(2))
                else:  # продолжение скаляра
                    rest = unquoted(line)
                self.assertNotIn(
                    ": ",
                    rest,
                    "%s: скалярное значение с `: ` вне кавычек (невалидный YAML): %r"
                    % (folder, line[:120]),
                )
            self.assertEqual([], sorted(set(keys) - ALLOWED_KEYS), "%s: неизвестные ключи" % folder)
            self.assertEqual({"name", "description"}, set(keys), "%s: набор ключей frontmatter" % folder)

    def test_name_matches_folder(self):
        for folder in skill_dirs():
            fm, _ = frontmatter_lines(read_lines(folder), folder)
            names = [l for l in fm if l.startswith("name:")]
            self.assertEqual(1, len(names), "%s: ровно одна строка name" % folder)
            value = names[0].split(":", 1)[1].strip()
            self.assertRegex(value, NAME_RE)
            self.assertEqual(folder, value, "%s: name не равен имени папки" % folder)

    def test_body_starts_with_heading(self):
        for folder in skill_dirs():
            lines = read_lines(folder)
            _, end = frontmatter_lines(lines, folder)
            body = [l for l in lines[end + 1:] if l.strip()]
            self.assertTrue(body, "%s: пустое тело SKILL.md" % folder)
            self.assertTrue(
                body[0].startswith("# "),
                "%s: тело должно начинаться с заголовка, а не %r" % (folder, body[0][:60]),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
