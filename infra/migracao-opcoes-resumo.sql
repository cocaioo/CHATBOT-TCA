-- Opções do resumo (#33): nível de detalhamento e documentos relacionados no integrado.
-- Execute uma vez em cada banco existente. Os resumos antigos ficam como "padrao" e independentes.
ALTER TABLE IF EXISTS resumos ADD COLUMN IF NOT EXISTS detalhamento varchar(10) NOT NULL DEFAULT 'padrao';
ALTER TABLE IF EXISTS resumos ADD COLUMN IF NOT EXISTS relacionados boolean NOT NULL DEFAULT false;
