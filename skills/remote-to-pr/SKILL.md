---
name: remote-to-pr
description: Abre um PR, ou atualiza o corpo de um PR existente, em fluxo remoto e assincrono, sem ninguem para responder - segue a to-pr inteira (formato, estilo da casa, vinculos), monta Evidencias e Criterios de aceite a partir do relatorio do QA, aplica direto, sem perguntar, e no PR novo pede review do responsavel do issue (com @ num comentario quando o pedido falha). Use dentro de um workflow, como na issue-remote-implement (PR novo) e na pr-fix (PR existente).
---

# Remote to PR

A `to-pr` e a fonte unica do **formato** do PR. Esta skill so a adapta a um
fluxo remoto: ninguem esta olhando, entao nada espera resposta. Mudou o
formato na `to-pr`? Vale aqui na proxima execucao, sem tocar neste arquivo.

Dois ramos, pelo que quem chama passa:

- **head e base** → *PR novo*: os passos abaixo.
- **numero de um PR aberto** → *PR existente*: a secao do fim.

## Passos

1. **Invoque a skill `to-pr`** e siga o ramo *create* dela por inteiro:
   leitura do range, estilo da casa, evidencias, `TEMPLATE.md`, regra de
   ghostwriter e barra de exaustividade sobre o diff. As substituicoes
   abaixo valem por cima dela, e so elas.

   A **Qualidade de codigo** vem da verificacao que quem chamou ja rodou
   (na `issue-remote-implement`, a bateria do passo 5): um comando por
   linha, com o resultado dessa rodada. Nao rode a bateria de novo. Nada
   rodou? Use a declaracao da secao, com o motivo que quem chamou deu.

   As **Evidencias** seguem o criterio da `to-pr`: comparacao antes/depois
   no nivel do usuario e/ou visual, nunca a saida da bateria. No fluxo
   remoto quem capturou foi o QA (skill `issue-qa`), e quem chamou passa o
   caminho do relatorio da ultima rodada (`qa-<n>.md`). Use as capturas
   `antes`/`depois` dele, referenciadas como a *Publicacao* do system prompt
   manda: com bucket, cada par `qa<n>-c<k>-antes`/`-depois` e uma linha da
   tabela lado a lado `Antes` | `Depois` do `TEMPLATE.md`, rotulada `c<k>`
   (`**c1**<br>![c1 antes](<url-base>/qa2-c1-antes.png)` |
   `**c1**<br>![c1 depois](<url-base>/qa2-c1-depois.png)`); com artifact, o
   nome do arquivo e o link da run onde o artifact `evidencias-<issue>` fica,
   na lista empilhada. O
   runner tem navegador headless, Playwright e ffmpeg quando o consumidor os
   libera: "sem tela" nao e motivo de declaracao. A declaracao so vale quando
   o QA nao rodou (nenhuma ferramenta liberada) ou a mudanca nao tem nada
   observavel; nos dois casos, diga qual evidencia voce anexaria.

   A subsecao **Criterios de aceite** da secao QA e a tabela da ultima
   rodada do QA, com a coluna Evidencia trocada pelas referencias
   publicadas, mais a linha da rodada e do Ambiente. Criterio reprovado que
   a `issue-remote-implement` decidiu nao corrigir leva, na mesma celula,
   "Nao corrigido: <motivo>". QA que nao rodou usa a declaracao do
   `TEMPLATE.md`, com o motivo que quem chamou deu.

   **Premissa externa.** Corpo que se apoia em comportamento de terceiro
   (gateway, SDK, API, servico externo) segue a secao
   [Premissa externa](../issue-triage/AGENT-BRIEF.md#premissa-externa) do
   `AGENT-BRIEF.md`: a premissa nao conferida em fonte oficial entra marcada
   como nao verificada; a conferida leva o URL consultado.

2. **Base e head vem de quem chamou.** Quem chama ja definiu a base pela
   `issue-git-flow`. Use o par recebido, sem resolver pela branch padrao.

3. **Vinculos pela `issue-git-flow`.** As linhas de vinculo do topo do corpo
   seguem a tabela dela. Elas substituem a tabela de vinculos da `to-pr`,
   inclusive o `Parte de #<pai>` da sub-task. Depois de abrir, faca o
   vinculo nativo pela API (`addCloseIssueReferences`) e confira
   `closingIssuesReferences`, como a `issue-git-flow` manda — sempre,
   qualquer que seja a base.

4. **Abra o PR direto**, com o rascunho final, como o passo final do ramo
   *create* da `to-pr` ja faz.

   ```bash
   git push -u origin <head>
   gh pr create --base <base> --head <head> --title "<titulo>" --body-file <arquivo-temporario>
   ```

   O humano revisa o PR, nao o rascunho. As perguntas que a `to-pr`
   ainda faz antes de abrir (referencia ambigua, motivo da mudanca que nao
   aparece em lugar nenhum) e o aviso de idioma da casa diferente nao tem
   quem responda aqui: decida pelo melhor palpite e registre a decisao numa
   linha do comentario que quem chamou posta no issue. O **Por quê** sai do
   issue e do diff, sem nada que eles nao sustentem.

5. **Autoria.** Titulo e corpo seguem a regra de ghostwriter da `to-pr`: o
   corpo termina na ultima secao de conteudo, sem rodape "Generated with",
   sem link de sessao e sem mencao a agente. Excecao do fluxo remoto: os
   **commits** podem levar o trailer `Co-Authored-By`.

6. **Peca review do responsavel**, logo depois do vinculo, como diz o
   "Pedido de review" abaixo.

7. Devolva a quem chamou a URL do PR e o resultado do pedido de review.

Pronto quando o PR esta aberto da head para a base recebidas, o corpo comeca
pelas linhas de vinculo da `issue-git-flow`, o `closingIssuesReferences` do
PR lista cada issue do `Closes`, segue o `TEMPLATE.md` da `to-pr`, as
Evidencias e os Criterios de aceite vem do relatorio do QA (ou declaram por
que nao), termina na ultima secao de conteudo e o responsavel ou esta em
`reviewRequests`, ou recebeu o `@` do fallback, ou nao existe.

## Pedido de review

So no PR novo. Quem pedir nao e decisao sua: o workflow da rodada ja
resolveu o responsavel do issue e o informa no system prompt, numa frase que
comeca por **"Responsavel:"** (a mesma do handoff da `issue-async-first`).
Numa camada da stack, o responsavel ja vem como o do pai: cada camada pede
review assim que o PR dela abre. O corpo do PR nao leva `@` a ninguem: o
pedido de review ja poe o PR na fila de revisao, e o `@` so entra no
fallback.

1. **Sem responsavel** (`Responsavel: sem responsavel ...`, ou sem a frase
   no system prompt): nenhum review e pedido e ninguem e marcado. Devolva a
   quem chamou "sem responsavel identificavel", para o comentario final da
   rodada no issue dizer isso.

2. **Com logins**, leia quem ja esta pedido:

   ```bash
   gh pr view <url> --json reviewRequests --jq '[.reviewRequests[].login]'
   ```

   O `<numero>` dos comandos abaixo e o do PR, o fim da `<url>`.

   Login que ja esta em `reviewRequests` fica como esta: nada de pedir de
   novo nem de comentar. Para cada outro login, **um pedido por login**,
   para que uma falha so atinja aquele login:

   ```bash
   gh api -X POST repos/{owner}/{repo}/pulls/<numero>/requested_reviewers -f 'reviewers[]=<login>'
   ```

   Confira com o mesmo `gh pr view` do comeco. Falhou quem teve erro na
   chamada (usuario sem acesso ao repositorio, por exemplo, devolve HTTP
   422) ou nao aparece em `reviewRequests` depois dela.

3. **Fallback, so para quem falhou:** um comentario no PR, um so, que marca
   com `@` cada login que falhou e avisa que o PR espera a revisao dele:

   ```bash
   gh api -X POST repos/{owner}/{repo}/issues/<numero>/comments -f body='@<login> este PR espera a sua revisao. Nao consegui pedir a review pelo GitHub (<motivo curto>).'
   ```

   Ninguem falhou: nenhum comentario. O comentario tambem falhou? Registre
   para quem chamou e siga.

4. **A rodada segue.** Pedido de review ou fallback que falham nunca param
   a rodada nem impedem o PR, os labels ou o comentario final de quem
   chamou. Devolva, por login, o que aconteceu: review pedido, ja era
   reviewer, avisado por `@` no PR (com o motivo), ou nem isso.

## PR existente

Quem chama (a `pr-fix`) passa o numero do PR, a lista de pedidos feitos
com os commits, a bateria que rodou e o relatorio do QA (ou o motivo de nao
ter rodado). O corpo atual e o ponto de partida: a rodada acrescenta, nao
reescreve. Nao peca review nem marque ninguem aqui: o review foi pedido
quando o PR abriu, e quem esta revisando ja acompanha o PR.

1. **Leia o corpo atual:** `gh pr view <pr> --json body,closingIssuesReferences`.
   Corpo que nao segue o `TEMPLATE.md` da `to-pr` (PR escrito por uma
   pessoa, em outro formato) fica como esta: devolva a quem chamou "corpo
   fora do template, mantido", e o registro da rodada fica so no comentario
   dela.

2. **Atualize so as secoes que a rodada mudou**, com as regras da `to-pr`
   para cada uma; as linhas de vinculo do topo e as outras secoes ficam
   byte a byte:
   - **Alteracoes:** acrescente os itens da rodada, agrupados como a secao
     ja agrupa.
   - **Qualidade de codigo:** troque pelo resultado da bateria desta rodada.
   - **Configurando o ambiente** e **Como testar:** atualize quando algum
     pedido mudou o caminho ate a funcionalidade.
   - **Evidencias** e **Criterios de aceite:** com QA nesta rodada, troque
     pelas capturas e pela tabela da ultima rodada dele, como no passo 1 do
     PR novo. Sem QA, e com pedido que mudou a tela ou o comportamento,
     mantenha as capturas e acrescente, logo abaixo do titulo da secao, a
     linha "Capturas anteriores a correcao de <commit>: nao refletem
     <o que mudou>."

   Texto novo desta rodada que se apoia em comportamento de terceiro segue
   a mesma regra do PR novo: a secao
   [Premissa externa](../issue-triage/AGENT-BRIEF.md#premissa-externa) do
   `AGENT-BRIEF.md`.

3. **Aplique direto**, sem perguntar:
   `gh pr edit <pr> --body-file <arquivo-temporario>`. Depois confira que
   `closingIssuesReferences` lista os mesmos issues de antes.

Pronto quando o corpo do PR descreve o estado da head depois da rodada, nas
secoes que ela mudou, e os vinculos sao os mesmos de antes.
