-- Metadados do resumo: modelo utilizado e tempo de geração em segundos.
-- Execute uma vez em cada banco existente. Resumos antigos ficam com NULL nesses campos.
ALTER TABLE IF EXISTS resumos ADD COLUMN IF NOT EXISTS modelo varchar(80);
ALTER TABLE IF EXISTS resumos ADD COLUMN IF NOT EXISTS tempo_geracao_s double precision;
