"""Corpus de regressão do normalizador com frases reais de franquia e marketing.

Duas listas: o que DEVE virar outra coisa e o que NÃO pode mudar. Princípio: estragar uma palavra normal (falso
positivo) é pior que deixar de trocar (falso negativo); na dúvida, o normalizador não troca. "Não pode mudar"
compara sem diferenciar maiúsculas (a voz não lê caixa) e aceita só o ponto final que a pausa acrescenta.
"""
import time

import pytest

from motor.falado import normalizar
from motor.pronuncia import dicionario_global


def falado(texto: str) -> str:
    return normalizar(texto, dicionario_global()).texto


DEVE_VIRAR = [
    # "x" entre dois nomes próprios é "versus"
    ("Brasil x Argentina hoje.", "Brasil versus Argentina hoje."),
    # UFs: só com contexto de lugar; sigla seguida de número não é UF
    ("Assessoria de PR para franquias.", "Assessoria de pê érre para franquias."),
    ("AP 32 com vista para o mar.", "Á pê trinta e dois com vista para o mar."),
    ("Carro com AC e direção.", "Carro com á cê e direção."),
    ("Unidades em SP e RJ.", "Unidades em São Paulo e Rio de Janeiro."),
    ("Loja em Goiânia, GO.", "Loja em Goiânia, Goiás."),
    ("Lojas em SC e PR.", "Lojas em Santa Catarina e Paraná."),
    ("Rodovia SP-330.", "Rodovia ésse pê trezentos e trinta."),
    # siglas do dicionário em texto gritado: só com determinante antes
    ("VAMOS IR JUNTOS NESSA.", "Vamos ir juntos nessa."),
    ("VOCÊ IA GOSTAR DISSO.", "Você ia gostar disso."),
    ("DECLARE O IR ATÉ ABRIL.", "Declare o í érre até abril."),
    ("A IA VAI MUDAR SUA FRANQUIA.", "A i á vai mudar sua franquia."),
    ("Use IA no seu negócio.", "Use i á no seu negócio."),
    # número + unidade antes do dicionário; tb só em minúsculas
    ("Disco de 5 TB.", "Disco de cinco terabytes."),
    ("Eu tb quero.", "Eu também quero."),
    # ° ordinal x grau, pela palavra seguinte
    ("Moramos no 5° andar.", "Moramos no quinto andar."),
    ("Ficamos em 4° lugar.", "Ficamos em quarto lugar."),
    ("Na 5° série.", "Na quinta série."),
    ("Hoje faz 30°C.", "Hoje faz trinta graus Celsius."),
    ("Hoje faz 30° de temperatura.", "Hoje faz trinta graus de temperatura."),
    ("Fez 35° hoje.", "Fez trinta e cinco graus hoje."),
    # 0800 e 4004 em grupos de algarismos
    ("Ligue 0800 777 1234.", "Ligue zero oito zero zero, sete sete sete, um dois três quatro."),
    ("Ligue 0800-123-4567.", "Ligue zero oito zero zero, um dois três, quatro cinco meia sete."),
    ("Ligue 4004-1234.", "Ligue quatro zero zero quatro, um dois três quatro."),
    # sinal negativo antes de moeda e unidade
    ("Prejuízo de -R$ 2.000 no mês.", "Prejuízo de menos dois mil reais no mês."),
    ("Fez -5°C ontem.", "Fez menos cinco graus Celsius ontem."),
    # intervalos
    ("Retorno em 12-18 meses.", "Retorno em doze a dezoito meses."),
    ("Retorno 12-18 meses.", "Retorno de doze a dezoito meses."),
    ("Aberto das 9h-18h.", "Aberto das nove às dezoito horas."),
    ("Aberto 9h-18h.", "Aberto das nove às dezoito horas."),
    ("Das 8h30-18h.", "Das oito e trinta às dezoito horas."),
    # romano + de + mês é cardinal
    ("Rua XV de Novembro, 300.", "Rua Quinze de Novembro, trezentos."),
    ("Avenida Sete de Setembro.", "Avenida Sete de Setembro."),
    # moeda com ponto decimal, "3.000+", escala com decimal
    ("R$ 1.50 a unidade.", "Um real e cinquenta centavos a unidade."),
    ("3.000+ unidades vendidas.", "Mais de três mil unidades vendidas."),
    ("50+ franqueados.", "Mais de cinquenta franqueados."),
    ("Faturamos R$ 1,5 mi no ano.", "Faturamos um milhão e meio de reais no ano."),
    ("Alcançamos 1,5 mi de pessoas.", "Alcançamos um milhão e meio de pessoas."),
    ("Temos 1,2 mi seguidores.", "Temos um milhão e duzentos mil seguidores."),
    ("Faturou R$ 1,2 mi.", "Faturou um milhão e duzentos mil reais."),
    ("Captamos R$ 1,2 bi.", "Captamos um bilhão e duzentos milhões de reais."),
    ("Temos 1,2 mi de seguidores.", "Temos um milhão e duzentos mil seguidores."),
    ("Faturou R$ 0,5 mi.", "Faturou meio milhão de reais."),
    ("Saldo de R$ -50,00.", "Saldo de menos cinquenta reais."),
    ("Peças de 10-15 cm.", "Peças de dez a quinze centímetros."),
    ("Entre 9h-18h.", "Entre nove e dezoito horas."),
    ("Dia 1° de maio.", "Dia primeiro de maio."),
    ("Fez -3° ontem.", "Fez menos três graus ontem."),
    # siglas longas impronunciáveis são soletradas
    ("O BNDES aprovou.", "O bê ene dê é ésse aprovou."),
    # letras soltas em texto gritado
    ("TUDO PARA O SUCESSO DA SUA FRANQUIA.", "Tudo para o sucesso da sua franquia."),
    ("É A HORA DE INVESTIR AGORA.", "É a hora de investir agora."),
    # a palavra seguinte não atravessa a quebra de linha
    ("Linha 1\n\nLinha 2", "Linha um.\n\nLinha dois."),
    # dicionário com contexto
    ("Nosso case de sucesso.", "Nosso quêis de sucesso."),
    ("Por ex.: a loja.", "Por exemplo: a loja."),
    # dias da semana, km, medidas
    ("Atendimento seg a sex.", "Atendimento segunda a sexta."),
    ("Atendimento seg-sex.", "Atendimento segunda a sexta."),
    ("Fica no km 23 da rodovia.", "Fica no quilômetro vinte e três da rodovia."),
    ("Banner de 10 x 15 cm.", "Banner de dez por quinze centímetros."),
    # lista numerada: minúscula depois da vírgula
    ("1. Escolha a unidade\n2. Abra a loja", "Um, escolha a unidade.\nDois, abra a loja."),
    # invisíveis somem
    ("Fran­quia de su​cesso⁠ e‌ lucro﻿.", "Franquia de sucesso e lucro."),
    # faixa de dinheiro com escala no fim: escala e moeda valem para os dois números
    ("Retorno de R$ 8 a 12 mil por mês.", "Retorno de oito a doze mil reais por mês."),
    ("Investimento de R$ 80 a 120 mil.", "Investimento de oitenta a cento e vinte mil reais."),
    ("De R$ 1,5 a 2 milhões de faturamento.", "De um milhão e meio a dois milhões de reais de faturamento."),
    ("Entre R$ 50 e 80 mil.", "Entre cinquenta e oitenta mil reais."),
    ("Custo de R$ 500 a 2 mil.", "Custo de quinhentos a dois mil reais."),
    ("Capital de giro: R$ 15 mil a R$ 25 mil.", "Capital de giro: quinze mil reais a vinte e cinco mil reais."),
    ("Leve 3 por R$ 50 e 2 mil pontos.", "Leve três por cinquenta reais e dois mil pontos."),
    # data sem ano só com contexto; antes de substantivo é fração
    ("Aprovado por 9/10 clientes.", "Aprovado por nove em cada dez clientes."),
    ("Nota 10/10.", "Nota dez de dez."),
    ("Inscrições até 10/12.", "Inscrições até dez de dezembro."),
    ("Dia 13/06 às 19h no Teatro.", "Dia treze de junho às dezenove horas no Teatro."),
    ("Sábado, 13/06, às 19h.", "Sábado, treze de junho, às dezenove horas."),
    ("Abre 15/03.", "Abre quinze de março."),
    ("Venda 24/7 com a gente.", "Venda vinte e quatro por sete com a gente."),
    # hora com H maiúsculo
    ("LIVE HOJE ÀS 20H", "Laive hoje às vinte horas."),
    ("LIVE HOJE COM O CEO", "Laive hoje com o ci ai ôu."),
    ("Aberto das 9H às 18H.", "Aberto das nove horas às dezoito horas."),
    # ponto entre números: versão e data
    ("Versão 3.1.4 lançada.", "Versão três ponto um ponto quatro lançada."),
    ("Em 13.06.2026.", "Em treze de junho de dois mil e vinte e seis."),
    ("Foram 1.200.300 acessos.", "Foram um milhão duzentos mil e trezentos acessos."),
    # barra em lista de números; encurtadores de URL
    ("Prazo de 30/60/90 dias.", "Prazo de trinta, sessenta e noventa dias."),
    ("Visite bit.ly/abc123", "Visite bit ponto lí barra abc cento e vinte e três."),
    ("Links em linktr.ee/loja", "Linques em linktr ponto é é barra loja."),
    # termo com hífen próprio continua valendo
    ("Mande um e-mail hoje.", "Mande um imêil hoje."),
    ("O Wi-Fi é grátis.", "O uái fái é grátis."),
    ("O post e a live.", "O pôusti e a laive."),
    # texto gritado curto: caixa alta dos vizinhos indica palavra, não sigla
    ("VOU IR LÁ AMANHÃ.", "Vou ir lá amanhã."),
    ("AI MEU DEUS.", "Ai meu deus."),
    ("FRETE GRÁTIS PARA SP E RJ", "Frete grátis para São Paulo e Rio de Janeiro."),
    ("O ROI foi alto.", "O rói foi alto."),
    ("ROI e CAC importam.", "Rói e cáqui importam."),
    # romanos: ordinal só depois de nome de pessoa ou título, e só até X; depois de substantivo comum, cardinal
    ("Dom Pedro II foi imperador.", "Dom Pedro segundo foi imperador."),
    ("Dom Pedro I.", "Dom Pedro primeiro."),
    ("Henrique VIII teve seis esposas.", "Henrique oitavo teve seis esposas."),
    ("Rei Luís XIV.", "Rei Luís catorze."),
    ("Papa Bento XVI.", "Papa Bento dezesseis."),
    ("Rainha Elizabeth II.", "Rainha Elizabeth segunda."),
    ("Fase II do projeto.", "Fase dois do projeto."),
    ("Praça XV.", "Praça Quinze."),
    ("Capítulo IV.", "Capítulo quatro."),
    ("Nível I, II e III.", "Nível um, dois e três."),
    ("FASE III CONCLUÍDA", "Fase três concluída."),
    ("No século XXI tudo mudou.", "No século vinte e um tudo mudou."),
    # unidades depois de escala e fora da tabela antiga
    ("Mais de 50 mil m² de área.", "Mais de cinquenta mil metros quadrados de área."),
    ("Bateria de 5000 mAh.", "Bateria de cinco mil miliampères-hora."),
    ("Plano de 300 Mb de internet.", "Plano de trezentos megabits de internet."),
    ("Velocidade de 1 Gbps.", "Velocidade de um gigabit por segundo."),
    ("Plano de 500 Mbps.", "Plano de quinhentos megabits por segundo."),
    ("Celular com 128 GB.", "Celular com cento e vinte e oito gigas."),
    ("Zero km.", "Zero quilômetro."),
    ("O carro 0km.", "O carro zero quilômetro."),
    ("Carro 0 km.", "Carro zero quilômetro."),
    # hora como duração, metro com centímetros, zero hora
    ("1h30 de aula.", "Uma hora e trinta de aula."),
    ("O evento começa às 19h30.", "O evento começa às dezenove e trinta."),
    ("Ela tem 1,65 m de altura.", "Ela tem um metro e sessenta e cinco de altura."),
    ("Às 0h começa a promoção.", "À meia-noite começa a promoção."),
    ("Abre das 18h às 0h.", "Abre das dezoito horas à meia-noite."),
    ("Promo até as 0h!", "Promo até a meia-noite!"),
    ("Até 0h de hoje.", "Até meia-noite de hoje."),
    # algarismo por algarismo depois de senha, ramal, código, protocolo; disque/ligue com 3 algarismos é cardinal
    ("Senha: 1234.", "Senha: um dois três quatro."),
    ("Ramal 2045.", "Ramal dois zero quatro cinco."),
    ("Use o código 4821 no caixa.", "Use o código quatro oito dois um no caixa."),
    ("Ligue 190.", "Ligue cento e noventa."),
    ("Disque 100 agora.", "Disque cem agora."),
    ("Ligue 190 ou 192.", "Ligue cento e noventa ou cento e noventa e dois."),
    ("Ligue 10 vezes.", "Ligue dez vezes."),
    # moeda com o nome escrito depois não repete
    ("Custa R$ 1 real.", "Custa um real."),
    ("Custa R$ 50 reais.", "Custa cinquenta reais."),
    ("Faturou R$ 2 milhões de reais.", "Faturou dois milhões de reais."),
    # dia abreviado solto: com ponto e maiúscula, ou em lista de dias
    ("Sáb. aberto.", "Sábado aberto."),
    ("Ter. e Qui. tem aula.", "Terça e quinta tem aula."),
    ("Sáb. 9h-13h", "Sábado das nove às treze horas."),
    ("Aberto até Sáb.", "Aberto até sábado."),
    ("Abrimos Seg, Qua e Sex. Venha!", "Abrimos segunda, quarta e sexta. Venha!"),
    # ponto de abreviação não abre frase
    ("Meu ex. disse isso.", "Meu ex. disse isso."),
    ("Nº. 45.", "Número quarenta e cinco."),
    # sigla de 2 letras com vogal, claramente sigla (determinante antes ou "é" depois), é soletrada
    ("O PE na estrada.", "O pê é na estrada."),
    ("CE é o Ceará.", "Cê é é o Ceará."),
    ("Recife, PE.", "Recife, Pernambuco."),
    # hashtag passa pelo dicionário
    ("Siga #marketingdigital agora.", "Siga réxitégui márquetin digital agora."),
    ("Use #MarketingDigital.", "Use réxitégui márquetin digital."),
    ("Siga #postagem e #empreendedorismo.", "Siga réxitégui postagem e réxitégui empreendedorismo."),
    # data com mês de 1 algarismo só com contexto forte; sem ele é fração
    ("Evento dia 5/3 às 19h.", "Evento dia cinco de março às dezenove horas."),
    ("Inscrições até 10/5.", "Inscrições até dez de maio."),
    ("Promo válida de 1/4 a 30/4.", "Promo válida de primeiro de abril a trinta de abril."),
    ("A partir de 5/3 abrimos.", "A partir de cinco de março abrimos."),
    ("Comprou 1/4 da pizza.", "Comprou um quarto da pizza."),
    ("Reduz até 1/3 do consumo.", "Reduz até um terço do consumo."),
    ("De 1/3 a 2/3 do público.", "De um terço a dois terços do público."),
    # "+" com espaço é soma; "+500" colado é "mais de"
    ("Kit + 2 brindes.", "Kit mais dois brindes."),
    ("R$ 500 + 10x de R$ 150.", "Quinhentos reais mais dez vezes de cento e cinquenta reais."),
    ("1 + 1 = 2", "Um mais um igual a dois."),
    ("+500 clientes.", "Mais de quinhentos clientes."),
    # "MM" (maiúsculo) é milhão; moeda sem escala não engole letra colada
    ("Faturamento de 1MM.", "Faturamento de um milhão."),
    ("Faturou R$ 1MM.", "Faturou um milhão de reais."),
    ("Peça de 5 mm.", "Peça de cinco milímetros."),
    # " - " antes de número separa (endereço, placar); "menos" só com o hífen colado
    ("Al. Santos, 1000 - 3º andar.", "Alameda Santos, mil, terceiro andar."),
    ("Rua A, 100 - 2º andar.", "Rua A, cem, segundo andar."),
    ("São 3 - 0.", "São três, zero."),
    ("Ficou em -2 graus.", "Ficou em menos dois graus."),
    # dias abreviados em minúsculas, com ponto, em lista
    ("Aulas seg., qua. e sex. às 19h.", "Aulas segunda, quarta e sexta às dezenove horas."),
    ("Plantão sáb. e dom. Venha!", "Plantão sábado e domingo. Venha!"),
    # abreviações e termos do dicionário
    ("Rod. Anhanguera, km 20.", "Rodovia Anhanguera, quilômetro vinte."),
    ("Obs: traga documento.", "Observação: traga documento."),
    ("Obs. traga documento.", "Observação traga documento."),
    ("Loja em Maceió, AL.", "Loja em Maceió, Alagoas."),
    ("Faça o follow-up hoje.", "Faça o fálou ápi hoje."),
    ("Use o voucher na loja.", "Use o váucher na loja."),
    ("Mande um direct.", "Mande um dairéct."),
    ("Disponível para iOS.", "Disponível para ai ó ésse."),
    ("O COO chegou.", "O cê ó ó chegou."),
    ("Fale com o SAC.", "Fale com o sáqui."),
    # lista de UFs com contexto de lugar vale para as ambíguas
    ("Ele vai em SE e AL este mês.", "Ele vai em Sergipe e Alagoas este mês."),
    # decimal ",5" em peso e medida é "e meio"
    ("Pacote de 1,5 kg.", "Pacote de um quilo e meio."),
    ("Faltam 2,5 km.", "Faltam dois quilômetros e meio."),
    ("Leve 0,5 kg.", "Leve meio quilo."),
]

NAO_PODE_MUDAR = [
    "Fizemos um raio X completo da operação.",
    "Geração X e geração Z.",
    "O modelo X é ótimo.",
    "Pokémon GO voltou.",
    "Em caso de dúvida, case com ela.",
    "Encontrei meu ex. Ele mudou muito.",
    "Seja dono do seu negócio.",
    "Vamos juntos nessa jornada.",
    "A melhor franquia do Brasil.",
    "Ele ia sair cedo.",
    "Se você quer crescer, fale com a gente.",
    "O plano A é o melhor.",
    "A UNICEF ajuda.",
    "A FIESP apoia o evento.",
    "Segundo o SENAC a franquia cresce.",
    "A ABRASEL apoia.",
    "Seja bem-vindo à nossa rede.",
    "Pague com cartão ou boleto.",
    # termo do dicionário colado a hífen é outra palavra
    "Post-it na mesa.",
    "O top-down funciona.",
    "Live-action da Disney.",
    "O lead-time caiu.",
    "Fazer um link-building.",
    "Site-oficial da marca.",
    "Pré-live e pós-post.",
    # romano fora de contexto não vira sigla-palavra nem ordinal; letra que não é romano fica
    "Assisti Rocky II ontem.",
    "Classe A e B.",
    "Vi e falei com ela.",
    "VI E FALEI COM ELA.",
    "Copa do Mundo.",
    # "ter" verbo e "dom" palavra não são dia da semana
    "Ele vai ter. E depois?",
    "Quero ter e qui sabe mais.",
    "Ela tem o dom de vender.",
    "Pokémon GO voltou.",
    "Falei com o Rod ontem.",
    "Ele vai ter. E depois?",
    "Vou ao cinema em sex.",
]


@pytest.mark.parametrize("texto,esperado", DEVE_VIRAR)
def test_deve_virar(texto, esperado):
    assert falado(texto) == esperado


@pytest.mark.parametrize("texto", NAO_PODE_MUDAR)
def test_nao_pode_mudar(texto):
    assert falado(texto).casefold() == texto.casefold()


@pytest.mark.parametrize("texto", ["1" * 5000, "R$ " + "9" * 5000, "Tem " + "7" * 20 + " lojas."])
def test_numero_enorme_nao_quebra(texto):
    saida = falado(texto)
    assert saida and not any(c.isdigit() for c in saida)


def test_token_enorme_sem_espaco_e_rapido():
    inicio = time.perf_counter()
    falado("-1" * 25000)
    assert time.perf_counter() - inicio < 1.0


def test_residuos_viram_aviso_e_nao_vao_para_a_voz():
    r = normalizar("Pré- e pós-venda.", dicionario_global())
    assert r.texto == "Pré e pós-venda."
    assert r.avisos and "-" in r.avisos[0]


@pytest.mark.parametrize("texto", [
    "\n" * 50000, " " * 50000, "\t" * 50000, " \n" * 25000, "SP, " * 12500, "em SP e " * 6000, "o lead " * 7000,
    "por ex. " * 6000, "5° andar " * 5000, "1° de " * 8000, "a & b " * 8000, "a + b = c " * 5000,
    "Fase II, " * 5000, "VOU IR " * 7000, "a" * 50000, "A" * 50000, "Rei XIV " * 6000,
], ids=lambda t: repr(t[:8]))
def test_texto_longo_repetitivo_e_rapido(texto):
    inicio = time.perf_counter()
    falado(texto)
    assert time.perf_counter() - inicio < 2.0
