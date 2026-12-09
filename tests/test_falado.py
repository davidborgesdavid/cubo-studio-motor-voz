"""Normalizador pt-BR: o texto escrito vira o texto como se fala (antes de ir para a voz)."""
import pytest

from motor.falado import cardinal, normalizar, ordinal
from motor.pronuncia import Dicionario, dicionario_global


def falado(texto: str) -> str:
    return normalizar(texto, dicionario_global()).texto


# ---- cardinais -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("n,esperado", [
    (0, "zero"), (1, "um"), (2, "dois"), (14, "catorze"), (16, "dezesseis"), (19, "dezenove"),
    (21, "vinte e um"), (100, "cem"), (101, "cento e um"), (110, "cento e dez"), (200, "duzentos"),
    (999, "novecentos e noventa e nove"), (1000, "mil"), (1001, "mil e um"), (1100, "mil e cem"),
    (1234, "mil duzentos e trinta e quatro"), (1500, "mil e quinhentos"), (2000, "dois mil"),
    (2026, "dois mil e vinte e seis"), (21000, "vinte e um mil"), (100000, "cem mil"),
    (1000000, "um milhão"), (1500000, "um milhão e quinhentos mil"), (2000000, "dois milhões"),
    (1000200, "um milhão e duzentos"), (3000000000, "três bilhões"),
])
def test_cardinal(n, esperado):
    assert cardinal(n) == esperado


@pytest.mark.parametrize("n,esperado", [
    (1, "uma"), (2, "duas"), (21, "vinte e uma"), (200, "duzentas"), (2200, "duas mil e duzentas"),
    (2000000, "dois milhões"), (232, "duzentas e trinta e duas"),
])
def test_cardinal_feminino(n, esperado):
    assert cardinal(n, feminino=True) == esperado


@pytest.mark.parametrize("n,fem,esperado", [
    (1, False, "primeiro"), (2, True, "segunda"), (10, False, "décimo"), (21, True, "vigésima primeira"),
    (100, False, "centésimo"), (342, False, "trecentésimo quadragésimo segundo"),
])
def test_ordinal(n, fem, esperado):
    assert ordinal(n, feminino=fem) == esperado


# ---- números no texto ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("Temos 1.500 clientes.", "Temos mil e quinhentos clientes."),
    ("Temos 1500 clientes.", "Temos mil e quinhentos clientes."),
    ("Cresceu 2,5 vezes.", "Cresceu dois vírgula cinco vezes."),
    ("São 3 lojas e 1 escritório.", "São três lojas e um escritório."),
    ("Abrimos 2 unidades e 200 vagas.", "Abrimos duas unidades e duzentas vagas."),
    ("Mais de 2.000 pessoas.", "Mais de duas mil pessoas."),
    ("Foram 21 semanas.", "Foram vinte e uma semanas."),
    ("1 dia", "Um dia."),
    ("2 problemas", "Dois problemas."),
    ("Versão 2.0 no ar.", "Versão dois ponto zero no ar."),
    ("Agente 007.", "Agente zero zero sete."),
    ("Caiu -5 pontos.", "Caiu menos cinco pontos."),
    ("2.000.000 pessoas", "Dois milhões de pessoas."),
])
def test_numeros_no_texto(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("O 1º lugar.", "O primeiro lugar."),
    ("A 2ª edição.", "A segunda edição."),
    ("O 3° colocado.", "O terceiro colocado."),
    ("A 21ª franquia.", "A vigésima primeira franquia."),
])
def test_ordinais(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Alta de 15%.", "Alta de quinze por cento."),
    ("Alta de 2,5%.", "Alta de dois vírgula cinco por cento."),
    ("Queda de -3%.", "Queda de menos três por cento."),
    ("Entre 10-20% dos leads.", "Entre dez e vinte por cento dos lides."),
])
def test_porcentagem(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Custa R$ 1.500.", "Custa mil e quinhentos reais."),
    ("Custa R$1.500,50.", "Custa mil e quinhentos reais e cinquenta centavos."),
    ("Faturou R$ 14,5 mi.", "Faturou catorze milhões e meio de reais."),
    ("Faturou R$ 14,7 mi.", "Faturou catorze milhões e setecentos mil reais."),
    ("Faturou R$ 1 mi.", "Faturou um milhão de reais."),
    ("Faturou R$ 2 bi.", "Faturou dois bilhões de reais."),
    ("Faturou R$ 3 milhões.", "Faturou três milhões de reais."),
    ("Investimento de R$ 50 mil.", "Investimento de cinquenta mil reais."),
    ("Investimento de R$ 2,5 mil.", "Investimento de dois mil e quinhentos reais."),
    ("Ganhe R$ 10k.", "Ganhe dez mil reais."),
    ("Só R$ 1,00.", "Só um real."),
    ("Só R$ 0,99.", "Só noventa e nove centavos."),
    ("Só R$ 1,01.", "Só um real e um centavo."),
    ("Só R$ 1.000.000.", "Só um milhão de reais."),
    ("Custa US$ 20.", "Custa vinte dólares."),
    ("12x de R$ 99/mês", "Doze vezes de noventa e nove reais por mês."),
    ("Valores em R$ no contrato.", "Valores em reais no contrato."),
])
def test_moeda(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Dia 07/12 tem live.", "Dia sete de dezembro tem laive."),
    ("Até 15/12/2026.", "Até quinze de dezembro de dois mil e vinte e seis."),
    ("Em 1/10 abre.", "Em primeiro de outubro abre."),
    ("Em 15/12/26 abre.", "Em quinze de dezembro de dois mil e vinte e seis abre."),
    ("Em 07.12.2026 abre.", "Em sete de dezembro de dois mil e vinte e seis abre."),
    ("Atendimento 24/7.", "Atendimento vinte e quatro por sete."),
    ("Metade: 1/2 dos clientes.", "Metade: meio dos clientes."),
    ("Uns 2/3 do público.", "Uns dois terços do público."),
])
def test_datas_e_frações(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Às 15h.", "Às quinze horas."),
    ("Às 15h30.", "Às quinze e trinta."),
    ("Às 15:30.", "Às quinze e trinta."),
    ("Às 15h00.", "Às quinze horas."),
    ("Das 9h às 18h.", "Das nove horas às dezoito horas."),
    ("Em 1h.", "Em uma hora."),
    ("Em 2h.", "Em duas horas."),
    ("Em 21h.", "Em vinte e uma horas."),
    ("Leva 30min.", "Leva trinta minutos."),
    ("Leva 1 min.", "Leva um minuto."),
])
def test_horas(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Vende 3x mais.", "Vende três vezes mais."),
    ("Vende 1x por dia.", "Vende uma vez por dia."),
    ("Foto 3x4.", "Foto três por quatro."),
    ("Corre 5 km.", "Corre cinco quilômetros."),
    ("Corre 1 km.", "Corre um quilômetro."),
    ("Pesa 2,5 kg.", "Pesa dois quilos e meio."),
    ("Pesa 2,25 kg.", "Pesa dois vírgula vinte e cinco quilos."),
    ("Pesa 500g.", "Pesa quinhentos gramas."),
    ("Loja de 120 m².", "Loja de cento e vinte metros quadrados."),
    ("Loja de 120m2.", "Loja de cento e vinte metros quadrados."),
    ("A 80 km/h.", "A oitenta quilômetros por hora."),
    ("Faz 30°C.", "Faz trinta graus Celsius."),
    ("Celular de 128GB.", "Celular de cento e vinte e oito gigas."),
    ("Tem 10k seguidores.", "Tem dez mil seguidores."),
    ("Tem 2,5 mil seguidores.", "Tem dois mil e quinhentos seguidores."),
    ("Tem 10 mi de views.", "Tem dez milhões de viús."),
    ("Tem 5M de views.", "Tem cinco milhões de viús."),
    ("Tem 10 mi seguidores.", "Tem dez milhões de seguidores."),
    ("Rede 5G.", "Rede cinco gê."),
    ("Vídeo em 4K.", "Vídeo em quatro cá."),
    ("De 10-20 dias.", "De dez a vinte dias."),
    ("Leva 2-3 semanas.", "Leva de duas a três semanas."),
    ("De 2020-2025.", "De dois mil e vinte a dois mil e vinte e cinco."),
])
def test_multiplicador_unidades_intervalos(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Ligue (11) 99876-5432.", "Ligue onze, nove nove oito sete meia, cinco quatro três dois."),
    ("CEP 01310-100.", "Cépi zero um três um zero, um zero zero."),
    ("CPF 123.456.789-00.", "Cê pê éfe um dois três, quatro cinco seis, sete oito nove, zero zero."),
])
def test_telefone_e_documentos(texto, esperado):
    assert falado(texto) == esperado


# ---- siglas --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("Informe o CNPJ.", "Informe o cê ene pê jota."),
    ("Informe o cnpj.", "Informe o cê ene pê jota."),
    ("Qual o ROI?", "Qual o rói?"),
    ("O CEO falou.", "O ci ai ôu falou."),
    ("Use um CRM.", "Use um cê érre ême."),
    ("Vendas B2B.", "Vendas bê tu bê."),
    ("Um SaaS novo.", "Um Sás novo."),
    ("Na ABF.", "Na á bê éfe."),
    ("Pague o INSS.", "Pague o í ene ésse ésse."),
    ("A ONU disse.", "A onu disse."),
    ("O FGTS caiu.", "O éfe gê tê ésse caiu."),
    ("Veja o PDF.", "Veja o pê dê éfe."),
    ("A XPTZ chegou.", "A xis pê tê zê chegou."),
    ("O SEBRAE ajuda.", "O sebrae ajuda."),
    ("CNPJ ativo.", "Cê ene pê jota ativo."),
    ("O PIX caiu.", "O pix caiu."),
    ("Ele ia sair.", "Ele ia sair."),
    ("A IA ajuda.", "A i á ajuda."),
])
def test_siglas(texto, esperado):
    assert falado(texto) == esperado


def test_texto_todo_em_maiusculas_nao_soletra_palavras():
    assert falado("COMPRE AGORA COM DESCONTO DE 50%!") == "Compre agora com desconto de cinquenta por cento!"
    assert falado("SÓ HOJE NA LOJA TOP") == "Só hoje na loja tópi."


def test_palavra_enfatizada_em_maiusculas_vira_minuscula():
    assert falado("Isso é MUITO importante.") == "Isso é muito importante."
    assert falado("ATENÇÃO: promoção.") == "Atenção: promoção."


# ---- UFs e abreviações ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("Estamos em SP.", "Estamos em São Paulo."),
    ("De SP, RJ e MG.", "De São Paulo, Rio de Janeiro e Minas Gerais."),
    ("Campinas/SP", "Campinas, São Paulo."),
    ("Recife - PE", "Recife, Pernambuco."),
    ("Aracaju, SE.", "Aracaju, Sergipe."),
    ("Lojas no RS e SC.", "Lojas no Rio Grande do Sul e Santa Catarina."),
    ("Ele SE foi.", "Ele se foi."),
    ("Vai para o DF.", "Vai para o Distrito Federal."),
])
def test_ufs(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("O Sr. Silva e a Dra. Ana.", "O Senhor Silva e a Doutora Ana."),
    ("vc sabe pq?", "Você sabe porque?"),
    ("Lojas, quiosques etc.", "Lojas, quiosques et cétera."),
    ("Lojas etc. e mais.", "Lojas et cétera e mais."),
    ("O nº 5.", "O número cinco."),
    ("Café c/ leite.", "Café com leite."),
    ("Coca x Pepsi.", "Coca versus Pepsi."),
])
def test_abreviacoes(texto, esperado):
    assert falado(texto) == esperado


# ---- anglicismos ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("Gere mais leads.", "Gere mais lides."),
    ("Um lead quente.", "Um lide quente."),
    ("Lead quente.", "Lide quente."),
    ("Faça uma live.", "Faça uma laive."),
    ("Dê feedback.", "Dê fidibéqui."),
    ("Marketing digital.", "Márquetin digital."),
    ("Mande um e-mail.", "Mande um imêil."),
    ("Mande um email.", "Mande um imêil."),
    ("Bons insights.", "Bons insáitis."),
    ("Veja o site.", "Veja o sáiti."),
    ("Poste nos stories e nos reels.", "Poste nos istóris e nos rius."),
    ("Rode Meta Ads.", "Rode Meta Édis."),
    ("Um case de sucesso.", "Um quêis de sucesso."),
    ("Franchising cresce.", "Frentchaizin cresce."),
])
def test_anglicismos(texto, esperado):
    assert falado(texto) == esperado


def test_palavras_normais_ficam_iguais():
    texto = "A casa da avó tem uma árvore bonita, e o céu está azul hoje."
    assert falado(texto) == texto


# ---- arroba, URLs, hashtags, emojis e símbolos ---------------------------------------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("Siga @cubosuite.", "Siga arroba cubosuite."),
    ("Siga @CuboSuite.", "Siga arroba cubo suite."),
    ("Siga @joao_silva.", "Siga arroba joao ânderláine silva."),
    ("Acesse prospecta.digital.", "Acesse prospecta ponto digital."),
    ("Acesse https://www.cubosuite.com.br/planos.", "Acesse cubosuite ponto com ponto bê érre barra planos."),
    ("Escreva para contato@prospecta.digital.", "Escreva para contato arroba prospecta ponto digital."),
    ("Use #reels.", "Use réxitégui rius."),
    ("Use #MarketingDigital.", "Use réxitégui márquetin digital."),
    ("Somos o #1.", "Somos o número um."),
    ("Bora 🚀🔥 vender!", "Bora vender!"),
    ("Pão & café.", "Pão e café."),
    ("+50 clientes.", "Mais de cinquenta clientes."),
    ("Lucro = receita.", "Lucro igual a receita."),
    ("Tudo pronto — agora é vender.", "Tudo pronto, agora é vender."),
    ("Cliente e/ou parceiro.", "Cliente e ou parceiro."),
])
def test_arroba_url_hashtag_simbolos(texto, esperado):
    assert falado(texto) == esperado


def test_marcadores_de_lista_viram_pausa():
    texto = "Benefícios:\n- mais leads\n- mais vendas\n• menos custo"
    assert falado(texto) == "Benefícios:\nMais lides.\nMais vendas.\nMenos custo."


def test_lista_numerada():
    assert falado("1. Planeje\n2. Execute") == "Um, planeje.\nDois, execute."


def test_markdown_some():
    assert falado("**Atenção**: leia _isto_.") == "Atenção: leia isto."


def test_nenhum_digito_sobra():
    saida = falado("Código covid19, lote A4 e 3 coisas.")
    assert not any(c.isdigit() for c in saida)


# ---- substituições e determinismo ----------------------------------------------------------------------------

def test_substituicoes_listam_o_que_mudou():
    r = normalizar("Gere leads em SP com 15% de ROI.", dicionario_global())
    pares = {(s["termo"], s["falado"]) for s in r.substituicoes}
    assert ("leads", "lides") in pares
    assert ("SP", "São Paulo") in pares
    assert ("15%", "quinze por cento") in pares
    assert ("ROI", "rói") in pares


def test_substituicoes_sem_repeticao():
    r = normalizar("lead, lead e lead.", dicionario_global())
    assert [s["termo"] for s in r.substituicoes] == ["lead"]


def test_deterministico():
    texto = "Em 07/12, às 15h, a ABF mostrou R$ 14,5 mi em leads de SP."
    assert falado(texto) == falado(texto)


def test_texto_sem_dicionario_usa_so_regras():
    assert normalizar("Gere 2 leads.", Dicionario()).texto == "Gere dois leads."


def test_exemplo_completo():
    texto = "Em 07/12, às 15h, a ABF mostrou R$ 14,5 mi em leads de SP."
    assert falado(texto) == ("Em sete de dezembro, às quinze horas, a á bê éfe mostrou catorze milhões e meio "
                             "de reais em lides de São Paulo.")


@pytest.mark.parametrize("texto,esperado", [
    ("Os KPIs e os CEOs da ONG.", "Os cá pê ís e os ci ai ôus da ôngui."),
    ("No século XXI, Dom Pedro II reinou.", "No século vinte e um, Dom Pedro segundo reinou."),
    ("Ligue 99876-5432 ou 3456-7890.",
     "Ligue nove nove oito sete meia, cinco quatro três dois ou três quatro cinco meia, sete oito nove zero."),
    ("Fale no +55 11 99876-5432.", "Fale no mais cinco cinco, onze, nove nove oito sete meia, cinco quatro três dois."),
    ("Black Friday: até 70% OFF!", "Bléqui fráidei: até setenta por cento ófi!"),
    ("Fatura R$ 300 mil/mês e tem payback de 18 meses.",
     "Fatura trezentos mil reais por mês e tem peibéqui de dezoito meses."),
    ("Evento dia 15/03 às 19h30 no Expo Center Norte - SP.",
     "Evento dia quinze de março às dezenove e trinta no Expo Center Norte, São Paulo."),
    ("A COVID-19 mudou tudo.", "A covid dezenove mudou tudo."),
    ("Nota 10/10!", "Nota dez de dez!"),
    ("A taxa é de 0,5% a.m.", "A taxa é de zero vírgula cinco por cento ao mês."),
    ("O preço subiu de R$10 para R$12,50.", "O preço subiu de dez reais para doze reais e cinquenta centavos."),
    ("Somos a 1ª rede com 1.200 lojas.", "Somos a primeira rede com mil e duzentas lojas."),
    ("DIA 07/12 TEM LIVE NO INSTAGRAM, NÃO PERCA!", "Dia sete de dezembro tem laive no instagram, não perca!"),
    ("É o Ricardo, CEO da Cubo, falando de BH.", "É o Ricardo, ci ai ôu da Cubo, falando de bê agá."),
])
def test_roteiros_reais(texto, esperado):
    assert falado(texto) == esperado
