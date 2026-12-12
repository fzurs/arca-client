"""La skill para agentes (plugins/arca-client) tiene que coincidir con la API pública.

Si se renombra un método, un parámetro o un símbolo exportado, estos tests fallan hasta
actualizar la skill.
"""

import ast
import inspect
import json
import re
import textwrap
from pathlib import Path

import pytest

import arca_client
from arca_client import WSAA, WSCDC, WSFE, WSPCI

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "arca-client"
SKILL = PLUGIN / "skills" / "arca-client"
DOCS = sorted(SKILL.rglob("*.md"))

# Nombres de variable que la skill usa para cada cliente (`wsfe.x(...)` o `wsfe().x(...)`).
CLIENTES = {"wsfe": WSFE, "wscdc": WSCDC, "wspci": WSPCI, "wsaa": WSAA}


def _version_pyproject() -> str:
    texto = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^version = "([^"]+)"', texto, re.MULTILINE).group(1)


def _bloques_python(doc: Path) -> list[str]:
    # También los bloques indentados dentro de una lista.
    patron = re.compile(r"^( *)```python\n(.*?)^\1```", re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(m.group(2)) for m in patron.finditer(doc.read_text(encoding="utf-8"))]


def _bloques() -> list[tuple[str, str]]:
    return [
        (f"{doc.relative_to(SKILL)}#{i}", codigo)
        for doc in DOCS
        for i, codigo in enumerate(_bloques_python(doc))
    ]


def test_hay_documentos():
    assert (SKILL / "SKILL.md").is_file()
    assert len(DOCS) > 1


def test_frontmatter():
    texto = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", texto, re.DOTALL)
    assert match, "SKILL.md tiene que empezar con frontmatter YAML"
    campos = dict(linea.split(": ", 1) for linea in match.group(1).splitlines() if ": " in linea)
    assert campos["name"] == SKILL.name
    assert 0 < len(campos["description"]) <= 1024


def test_versiones_sincronizadas():
    version = _version_pyproject()
    plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text("utf-8"))
    marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text("utf-8"))
    (entrada,) = [p for p in marketplace["plugins"] if p["name"] == plugin["name"]]
    assert plugin["version"] == version
    assert entrada["version"] == version
    assert (ROOT / entrada["source"]).resolve() == PLUGIN

    menor = ".".join(version.split(".")[:2])
    assert f"arca-client {menor}.x" in (SKILL / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("doc", DOCS, ids=lambda d: str(d.relative_to(SKILL)))
def test_links_relativos_existen(doc):
    for destino in re.findall(r"\]\(([^)#\s]+)\)", doc.read_text(encoding="utf-8")):
        if "://" in destino:
            continue
        assert (doc.parent / destino).exists(), f"{doc.name}: link roto a {destino}"


def _cliente(nodo: ast.expr):
    """La clase de `wsfe` en `wsfe.x` o en `wsfe().x`, o None."""
    if isinstance(nodo, ast.Call):
        nodo = nodo.func
    if isinstance(nodo, ast.Name):
        return CLIENTES.get(nodo.id)
    return None


def _verificar_kwargs(funcion, llamada: ast.Call, donde: str) -> None:
    try:
        firma = inspect.signature(funcion)
    except (TypeError, ValueError):
        return
    if any(p.kind is p.VAR_KEYWORD for p in firma.parameters.values()):
        return
    for kw in llamada.keywords:
        if kw.arg is not None:
            assert kw.arg in firma.parameters, f"{donde}: {funcion.__qualname__} no tiene {kw.arg}="


@pytest.mark.parametrize(("donde", "codigo"), _bloques(), ids=[d for d, _ in _bloques()])
def test_bloques_python_usan_la_api_real(donde, codigo):
    arbol = ast.parse(codigo)
    importados = {}
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.ImportFrom) and (nodo.module or "").startswith("arca_client"):
            modulo = __import__(nodo.module, fromlist=["_"])
            for alias in nodo.names:
                assert hasattr(modulo, alias.name), f"{donde}: {nodo.module}.{alias.name}"
                importados[alias.asname or alias.name] = getattr(modulo, alias.name)

    for nodo in ast.walk(arbol):
        # wsfe.metodo / wsfe().metodo
        if isinstance(nodo, ast.Attribute) and (clase := _cliente(nodo.value)):
            assert hasattr(clase, nodo.attr), f"{donde}: {clase.__name__}.{nodo.attr}"
        # Enum.MIEMBRO, WSAA.from_alias, etc. sobre nombres importados de arca_client
        if (
            isinstance(nodo, ast.Attribute)
            and isinstance(nodo.value, ast.Name)
            and nodo.value.id in importados
        ):
            objeto = importados[nodo.value.id]
            assert hasattr(objeto, nodo.attr), f"{donde}: {nodo.value.id}.{nodo.attr}"
        if not isinstance(nodo, ast.Call):
            continue
        funcion = None
        if isinstance(nodo.func, ast.Name) and nodo.func.id in importados:
            funcion = importados[nodo.func.id]
        elif isinstance(nodo.func, ast.Attribute):
            if clase := _cliente(nodo.func.value):
                funcion = getattr(clase, nodo.func.attr, None)
            elif isinstance(nodo.func.value, ast.Name) and nodo.func.value.id in importados:
                funcion = getattr(importados[nodo.func.value.id], nodo.func.attr, None)
        if callable(funcion):
            _verificar_kwargs(funcion, nodo, donde)


@pytest.mark.parametrize("doc", DOCS, ids=lambda d: str(d.relative_to(SKILL)))
def test_metodos_citados_en_el_texto_existen(doc):
    texto = doc.read_text(encoding="utf-8")
    for var, metodo in re.findall(r"`(wsfe|wscdc|wspci|wsaa)(?:\(\))?\.(\w+)", texto):
        assert hasattr(CLIENTES[var], metodo), f"{doc.name}: {var}.{metodo}"
    for metodo in re.findall(r"`((?:create|get|verify|last)_\w+)(?![\w*])", texto):
        assert any(hasattr(c, metodo) for c in CLIENTES.values()), f"{doc.name}: {metodo}"


def test_excepciones_citadas_existen():
    texto = "\n".join(doc.read_text(encoding="utf-8") for doc in DOCS)
    patron = r"`((?:WS\w*|Arca)Error|PersonaNoEncontrada|RespuestaNoReconocida)`"
    for nombre in set(re.findall(patron, texto)):
        assert hasattr(arca_client, nombre), nombre
