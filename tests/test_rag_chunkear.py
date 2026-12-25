"""rag.chunkear on a paragraph longer than a chunk: the overlap must be applied ONCE.

It split long paragraphs with a step of (tamano - solape), which already overlaps the pieces,
and then prefixed every chunk with the last `solape` characters of the previous one again:
160 repeated characters and chunks of 581 for a limit of 500.
"""
import rag

LARGO = " ".join(f"palabra{i:03d}" for i in range(150))  # one paragraph, ~1,500 characters


def test_no_chunk_exceeds_its_size_plus_one_overlap():
    for c in rag.chunkear("Intro corta.\n\n" + LARGO):
        assert len(c) <= rag.TAMANO_CHUNK + rag.SOLAPE + 1, len(c)


def test_consecutive_pieces_of_a_long_paragraph_repeat_only_one_overlap():
    chunks = rag.chunkear(LARGO)
    for anterior, siguiente in zip(chunks, chunks[1:]):
        cuerpo = siguiente[rag.SOLAPE + 1:]  # what is left after the overlap prefix and its space
        repetido = max(n for n in range(len(cuerpo) + 1) if anterior.endswith(cuerpo[:n]) or n == 0)
        assert repetido == 0, f"{repetido} characters repeated beyond the overlap"


def test_nothing_of_the_text_is_lost():
    chunks = rag.chunkear(LARGO)
    for i in range(150):
        assert any(f"palabra{i:03d}" in c for c in chunks), i


def test_a_long_bullet_list_keeps_its_line_breaks():
    """Cutting at words must not flatten a long list into one line (the LLM and the citations
    would see '- a - b - c'). Found by the reviewer agent on #68."""
    lista = "\n".join(f"- logro {i} con bastante texto descriptivo" for i in range(30))

    chunks = rag.chunkear(lista)

    assert len(chunks) > 1
    assert all("\n- logro" in c for c in chunks), [c[:80] for c in chunks]


def test_a_word_longer_than_a_chunk_is_cut_hard():
    largo = "x" * (rag.TAMANO_CHUNK * 2 + 7)

    chunks = rag.chunkear(largo)

    assert len(chunks) == 3
    assert all(len(c) <= rag.TAMANO_CHUNK + rag.SOLAPE + 1 for c in chunks)
