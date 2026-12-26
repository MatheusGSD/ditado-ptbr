"""Junta os avisos de licença de tudo que vai dentro do programa. Uso: python licencas.py <LICENSE do whisper.cpp>"""
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).resolve().parent
app = here.parent
meta = json.loads(subprocess.run(
    ["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", "x86_64-pc-windows-msvc"],
    cwd=app, capture_output=True, check=True).stdout)
parts = ["O Ditado usa os componentes abaixo. Cada um continua sob a licença do seu autor.\n"]
def add(title, text):
    parts.append("=" * 78 + "\n" + title + "\n" + "=" * 78 + "\n\n" + text.strip() + "\n")
mit = pathlib.Path(sys.argv[1]).read_text(encoding="utf8")
add("whisper.cpp / ggml (MIT)", mit)
add("Silero VAD (MIT)", mit.replace(mit.split("\n")[2], "Copyright (c) 2020-present Silero Team"))
for f in sorted((app / "vendor" / "transcribe" / "licencas").glob("*.txt")):
    add("Segundo motor de voz: " + f.stem.replace("-LICENSE", ""), f.read_text(encoding="utf8"))
add("Biblioteca do Visual C++ (msvcp140, vcruntime140)", "Distribuída com o programa conforme a licença do Microsoft Visual Studio para arquivos redistribuíveis.")
for f, t in (("OFL-Figtree.txt", "Fonte Figtree (OFL)"), ("OFL-EBGaramond.txt", "Fonte EB Garamond (OFL)"), ("LICENSE-lucide.txt", "Ícones Lucide (ISC)")):
    add(t, (app / "assets" / f).read_text(encoding="utf8"))
# só o que entra no programa: segue as dependências normais, sem as de teste e de compilação
nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
seen, todo = set(), [meta["resolve"]["root"]]
while todo:
    i = todo.pop()
    if i in seen: continue
    seen.add(i)
    todo += [d["pkg"] for d in nodes[i]["deps"] if any(k["kind"] is None for k in d["dep_kinds"])]
same, missing = {}, []
for p in sorted(meta["packages"], key=lambda p: p["name"]):
    if p["id"] not in seen or p["source"] is None: continue
    name = f'{p["name"]} {p["version"]} ({p["license"] or "ver arquivo"})'
    d = pathlib.Path(p["manifest_path"]).parent
    fs = [f for f in sorted(d.iterdir()) if f.is_file() and f.name.upper().startswith(("LICEN", "COPYING", "NOTICE", "UNLICENSE"))]
    if not fs: missing.append(name)
    for f in fs: same.setdefault(f.read_text(encoding="utf8", errors="replace").strip(), []).append(name)
for text, names in same.items():
    add("\n".join(dict.fromkeys(names)), text)
if missing: add("Sem arquivo de licença no pacote; vale a licença indicada", "\n".join(missing))
(here / "LICENCAS.txt").write_text("\n".join(parts), encoding="utf-8-sig")
print(len(seen) - 1, "componentes,", len(missing), "sem arquivo")
