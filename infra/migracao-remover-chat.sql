-- Remove as tabelas do chat do primeiro trabalho. Execute uma vez em cada banco existente.
-- As mensagens saem antes porque dependem das conversas.
DROP TABLE IF EXISTS mensagens;
DROP TABLE IF EXISTS conversas;
