# Minha carteira local

Controle pessoal de ativos, notas por questionário, percentuais por classe e simulação de aportes. A interface usa React. O serviço Python só escuta em `127.0.0.1:8765` e guarda as posições em SQLite criptografado com SQLCipher.

## Configuração inicial

Os comandos abaixo são para Linux ou macOS, executados em um terminal na pasta do projeto. É necessário ter Python 3.10 ou posterior, com suporte a `venv` e `pip`, e Node.js 20.19+ ou 22.12+ com npm. Confira com `python3 --version`, `node --version` e `npm --version`. Se usar um gerenciador como nvm, selecione a versão do Node antes de executar os comandos.

Na pasta do projeto, instale as dependências e gere a interface:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
npm run build
```

As dependências Python incluem o SQLCipher. Caso a instalação falhe por falta de bibliotecas ou ferramentas de compilação, instale os pacotes de desenvolvimento do SQLCipher e do Python disponíveis para o seu sistema e tente novamente. Não é necessário configurar arquivo `.env` ou chave de API para iniciar a aplicação.

## Uso diário

Na pasta do projeto, inicie o serviço:

```bash
./start.sh
```

Abra [http://127.0.0.1:8765](http://127.0.0.1:8765) e mantenha o terminal aberto enquanto usar a aplicação. Na primeira abertura, escolha uma senha de pelo menos 12 caracteres. O banco nasce criptografado em `data/carteira.db`; a senha não é guardada e é necessária para abrir também as cópias do banco. Nas próximas vezes, inicie o serviço e desbloqueie a carteira com essa senha. Para encerrar, bloqueie a carteira na interface e pressione `Ctrl+C` no terminal.

Depois de atualizar o código ou as dependências, execute novamente `npm ci` quando necessário e `npm run build` antes de iniciar o serviço, para que ele use a versão atual da interface. Se as dependências Python mudarem, execute também `.venv/bin/python -m pip install -r requirements.txt`.

## Desenvolvimento da interface

Inicie o backend com `./start.sh`. Em outro terminal, na pasta do projeto, execute `npm run dev` e abra [http://127.0.0.1:5173](http://127.0.0.1:5173). O Vite encaminha `/api` ao serviço Python na porta 8765 e atualiza a interface durante o desenvolvimento. A primeira execução de `./start.sh` exige uma compilação prévia com `npm run build`. Encerre cada processo com `Ctrl+C` no respectivo terminal.

Por padrão, o banco fica em `data/carteira.db`. Opcionalmente, defina a variável de ambiente `PORTFOLIO_DB` ao iniciar o serviço para usar outro caminho; por exemplo, `PORTFOLIO_DB=/caminho/seguro/carteira.db ./start.sh`.

## Importar a posição inicial

Na aba **Ativos**, clique em **Importar tabela**. Você pode colar uma tabela Markdown com as colunas `Tipo`, `Ticker`, `Valor atual`, `Percentual`, `Nota` e `Quantidade`, incluindo o cabeçalho. O aplicativo extrai os ativos dela sem criar um arquivo intermediário.

Também aceita CSV com ponto e vírgula, um ativo por linha:

```text
classe;código;quantidade;valor em BRL;nota
Ações Nacionais;EXEMPLO3;10;250,00;5
```

As classes aceitas são `Ações Internacionais`, `Ações Nacionais`, `Fundos Imobiliários`, `REITs`, `Criptomoedas`, `Renda Fixa` e `Renda Fixa Internacional`. O texto importado não é gravado como arquivo separado. A nota informada serve de ponto de partida; ao responder todas as perguntas de uma ação ou FII, a nota passa a ser calculada pelas respostas. O mesmo questionário de ações vale para ativos na classe **Ações Internacionais**, incluindo ETFs.

Para atualizar a carteira, edite quantidade, valor atual ou preço no ativo. O valor atual informado é uma reserva até chegar uma cotação. Em renda fixa, o saldo informado é a avaliação usada. O histórico registra apenas operações feitas depois da importação.

## Modo demonstração

Com o servidor iniciado por `./start.sh`, clique em **Abrir demonstração com dados fictícios** na tela de desbloqueio. Também é possível trocar para a demonstração pelo botão no topo da carteira aberta; isso bloqueia a sessão da carteira real.

A demonstração usa uma carteira fictícia criada em um banco SQLite **em memória**, independente de `data/carteira.db`. Ela inclui ativos, percentuais, respostas, uma compra no histórico e proventos de exemplo. Você pode editar dados, simular aportes e registrar compras para mostrar o funcionamento. Ao clicar em **Encerrar demonstração** ou reiniciar o servidor, essas alterações desaparecem. As consultas externas de preços e proventos ficam desativadas nesse modo.

Uma faixa visível identifica as telas da demonstração. Para voltar aos seus dados, encerre o modo e desbloqueie a carteira com a senha.

## Cotações

O botão **Atualizar cotações** não exige chave de API. Ações brasileiras usam o fechamento da classe de ação no [Dados B3](https://dadosb3.com/api). ETFs americanos e REITs usam o preço publicado pelo [Yahoo Finance](https://finance.yahoo.com/), por meio de uma interface de dados sem contrato de estabilidade. BTC e ADA usam o [CoinGecko](https://docs.coingecko.com/reference/simple-price), e a conversão USD/BRL usa a PTAX de venda do [Banco Central](https://dadosabertos.bcb.gov.br/dataset/dolar-americano-usd-todos-os-boletins-diarios). A atualização é manual e envia somente os códigos dos ativos; quantidades e valores da carteira continuam locais.

A tela mostra o preço por unidade, a fonte e a data. Ações brasileiras são preços de fechamento, a PTAX é uma taxa de referência e os preços americanos podem ter atraso. Quando uma consulta falha, o último preço salvo ou o valor informado é mantido. Renda fixa continua com saldo informado. Também é possível definir USD/BRL manualmente na aba **Percentuais**. Se a interface de dados do Yahoo mudar, os preços americanos precisarão de outra fonte.

## Proventos brasileiros

Na aba **Proventos**, selecione o ano e clique em **Atualizar pelo Dados B3** para consultar dividendos, JCP e rendimentos em dinheiro das ações nacionais. A [API pública do Dados B3](https://dadosb3.com/api) permite consultar um ticker por vez sem chave e sem pagamento, sujeita a limites de uso. O Dados B3 é um serviço independente, não é a própria B3. A consulta envia somente os códigos das ações, sem quantidades, valores da carteira ou dados pessoais. A aplicação filtra a classe ON dos códigos terminados em 3, preserva os proventos já salvos quando uma consulta falha e guarda os eventos no banco criptografado. Duas parcelas de dividendos da FLRY3 pagas em 2026, ausentes da resposta da API em 16/12/2026, são incluídas a partir do [RI da Fleury](https://ri.fleury.com.br/jcp-e-dividendos/) com origem própria; se a API passar a devolvê-las, o aplicativo evita duplicá-las.

A tela separa os pagamentos com data até hoje, os futuros e os sem data, e detalha dividendos, JCP e rendimentos para cada ação. O gráfico reúne os valores brutos calculados por mês de pagamento. Cada cor representa uma ação; o trecho hachurado indica pagamento futuro. Selecione uma barra para ver quanto cabe a cada ação naquele mês. Eventos sem data de pagamento continuam na lista, mas não entram no gráfico. Proventos cuja data-com seja anterior à posição inicial cadastrada aparecem sem valor calculado e são contados na coluna **Sem cálculo**. O cadastro manual de anúncios foi retirado da interface.

As posições nacionais que já estavam no banco quando esta função foi adicionada recebem a quantidade atual como posição inicial em **1º de janeiro de 2026**, conforme a premissa de que não houve compras ou vendas dessas ações durante 2026. Novas compras, vendas e correções de quantidade feitas no aplicativo passam a alterar a posição na data correspondente. Para cada evento, o valor bruto estimado é a quantidade na data-com multiplicada pelo valor por ação. Pagamentos de 2026 cuja data-com foi em 2025 não entram no total por falta da posição histórica. A data de pagamento divulgada não confirma o crédito na corretora; JCP, impostos e ajustes também podem mudar o valor líquido recebido. Portanto, o total estimado pode diferir do total efetivamente creditado no aplicativo da corretora.

## Cálculo do aporte

O cálculo usa o patrimônio após o aporte para encontrar o déficit de cada classe frente ao percentual escolhido. Dentro da classe, distribui o valor final entre os ativos conforme a nota positiva **individual** e desconta a posição atual de cada um. Respeita quantidades inteiras em ações brasileiras e FIIs. Uma segunda distribuição da sobra das quantidades inteiras aproxima o resultado observado na AUVP. O cálculo não envia ordens de compra.

Na aba **Aportar**, digite `12000` para simular R$ 12.000,00. O campo insere os separadores de milhar enquanto você digita e aceita centavos com vírgula, como `12000,50`.

Cada sugestão tem um botão **Aportar**. Ele abre uma confirmação com a quantidade e o preço em BRL; você pode corrigi-los para refletir a operação efetiva. Ao confirmar, a aplicação atualiza a quantidade do ativo no banco criptografado, registra a compra no histórico e marca a linha como **Concluído**. As sugestões e seus valores permanecem iguais durante essa simulação, inclusive se você visitar outra aba e voltar. Para gerar uma nova lista com as posições atualizadas, clique em **Calcular** novamente ou recarregue a página. O botão registra a operação apenas na carteira local.

Este é um modelo inicial. A lógica interna da AUVP não é pública; compare a mesma posição, os mesmos preços, o mesmo câmbio e o mesmo aporte nas duas ferramentas. Ajustaremos a distribuição conforme os resultados observados.

## Segurança e cópias

O arquivo `data/carteira.db` é SQLCipher. A senha fica apenas na memória enquanto a carteira está aberta. O serviço usa um cookie de sessão sem acesso por JavaScript e limita a origem HTTP ao computador local. `data/`, `.env`, dependências e arquivos de banco ficam fora de Git por `.gitignore`.

Para fazer cópia, bloqueie a carteira ou pare o serviço e copie `data/carteira.db` para outro local seguro. A cópia continua criptografada e requer a mesma senha. Se criar um CSV de exportação fora da aplicação, proteja ou apague esse arquivo separadamente.

## Verificação

```bash
.venv/bin/python -m unittest discover -s tests -v
npm run build
npm run test:money
```
