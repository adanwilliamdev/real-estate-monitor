"""Importação de CSV/JSON com colunas em PT/EN e valores no formato brasileiro."""
import json

import numpy as np
import pytest

from src.data_ingestion.file_import import load_listings_file, parse_brl_number


class TestParseBrlNumber:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("R$ 1.250.000,00", 1_250_000.0),
            ("R$ 500.000", 500_000.0),
            ("1.250.000", 1_250_000.0),
            ("85 m²", 85.0),
            ("85,5", 85.5),
            ("85.5", 85.5),
            (320000, 320000.0),
            ("3 quartos", 3.0),
        ],
    )
    def test_valid(self, raw, expected):
        assert parse_brl_number(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "n/d", "R$", np.nan])
    def test_invalid_is_nan(self, raw):
        assert np.isnan(parse_brl_number(raw))


def _write(tmp_path, text, name="x.csv"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


class TestLoadListingsFile:
    def test_portuguese_columns_semicolon_and_brl_values(self, tmp_path):
        p = _write(
            tmp_path,
            "Código;Valor;Área;Quartos;Bairro;Cidade;Endereço;Link\n"
            "A1;R$ 750.000,00;80 m²;3 quartos;Pinheiros;São Paulo;Rua A;https://x/1\n"
            "A2;R$ 420.000;45 m²;1;Moema;São Paulo;Rua B;https://x/2\n",
        )
        df, rep = load_listings_file(p)
        assert rep.rows_kept == 2 and rep.mapped_columns["price"] == "Valor"
        assert df.loc[0, ["price", "area", "rooms"]].tolist() == [750_000.0, 80.0, 3.0]
        assert set(df["source"]) == {"file"} and df.loc[0, "source_id"] == "A1"

    def test_english_json_with_wrapper_key(self, tmp_path):
        p = _write(
            tmp_path,
            json.dumps({"listings": [{"id": "1", "price": 500000, "area": 60, "rooms": 2, "city": "Curitiba"}]}),
            "x.json",
        )
        df, _ = load_listings_file(p)
        assert len(df) == 1 and df.loc[0, "city"] == "Curitiba"

    def test_invalid_rows_and_duplicates_are_dropped_and_reported(self, tmp_path):
        p = _write(
            tmp_path,
            "id,preco,area\n1,500000,50\n2,0,50\n3,400000,\n1,510000,50\n",
        )
        df, rep = load_listings_file(p)
        assert len(df) == 1 and df.loc[0, "price"] == 510_000  # mantém o último duplicado
        assert rep.dropped == {"preço ou área inválidos": 2, "duplicados no arquivo": 1}

    def test_missing_required_column_gives_actionable_error(self, tmp_path):
        p = _write(tmp_path, "id,quartos\n1,2\n")
        with pytest.raises(ValueError, match="price"):
            load_listings_file(p)

    def test_default_city_fills_blank_cities_only(self, tmp_path):
        p = _write(tmp_path, "id,preco,area,cidade\n1,500000,50,Recife\n2,400000,40,\n")
        df, _ = load_listings_file(p, default_city="São Paulo")
        assert df["city"].tolist() == ["Recife", "São Paulo"]

    def test_id_is_stable_when_only_the_price_changes(self, tmp_path):
        """Sem coluna de id/URL, o id não pode depender do preço: senão toda
        redução viraria 'anúncio novo + anúncio removido'."""
        base = "endereco,preco,area,quartos,bairro,cidade\nRua A 10,{p},70,2,Moema,São Paulo\n"
        a, _ = load_listings_file(_write(tmp_path, base.format(p=500000), "a.csv"))
        b, _ = load_listings_file(_write(tmp_path, base.format(p=450000), "b.csv"))
        assert a.loc[0, "source_id"] == b.loc[0, "source_id"]

    def test_long_state_names_are_not_stored_in_2_char_column(self, tmp_path):
        p = _write(tmp_path, "id,preco,area,estado\n1,500000,50,São Paulo\n2,400000,40,sp\n")
        df, _ = load_listings_file(p)
        assert df["state"].isna().tolist() == [True, False] and df.loc[1, "state"] == "SP"

    def test_null_text_fields_are_stored_as_null_not_nan(self, tmp_path):
        """NaN em coluna de texto quebra em Postgres; o banco deve gravar NULL."""
        from src.data_storage.database import DatabaseManager

        df, _ = load_listings_file(_write(tmp_path, "id,preco,area,estado\n1,500000,50,São Paulo\n"))
        db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'n.db'}")
        db.save_listings(df)
        row = db.get_listings().iloc[0]
        assert row["state"] is None and row["source_id"] == "1" and row["source"] == "file"

    def test_unsupported_and_missing_files(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_listings_file(tmp_path / "nope.csv")
        with pytest.raises(ValueError, match="não suportado"):
            load_listings_file(_write(tmp_path, "x", "x.xyz"))
