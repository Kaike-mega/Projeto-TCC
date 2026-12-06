# Preparação para publicar a Plataforma de Eventos no Vercel

## O que foi ajustado
- Configurações de produção no `config/settings.py`.
- `STATIC_ROOT` para a coleta dos arquivos estáticos.
- Leitura de variáveis de ambiente do Vercel e do `.env` local.
- PostgreSQL persistente para as sessões do Django em produção.
- Dependências `dj-database-url` e `psycopg`.
- `.gitignore` para não enviar segredos, ambientes virtuais ou o SQLite local.
- Python 3.13, disponível no runtime Python do Vercel.

## Variáveis que deverão ser configuradas no Vercel
Em Project Settings > Environment Variables, adicionar:

- `DJANGO_SECRET_KEY`: uma chave secreta nova e forte do Django.
- `DJANGO_DEBUG`: `False`
- `SUPABASE_URL`: URL do projeto Supabase.
- `SUPABASE_PUBLISHABLE_KEY`: chave publishable do Supabase.
- `DATABASE_URL`: URL de conexão PostgreSQL persistente do Supabase.

Não coloque valores secretos neste arquivo nem no GitHub.

## Banco de sessões
O site guarda tokens do Supabase na sessão Django. Em produção, essas sessões precisam de banco persistente. O SQLite local não serve para isso no Vercel.

Depois de configurar `DATABASE_URL` no ambiente local (sem compartilhar a senha), execute:
    python manage.py migrate

Use a conexão PostgreSQL do Supabase e confirme que a migração criou a tabela `django_session`. Isso cria as tabelas internas do Django; não substitui nem apaga as tabelas da aplicação que já existem no Supabase.

## Publicação
O Vercel atualmente reconhece projetos Django pela presença do `manage.py` e configura o runtime. Não foi adicionado `vercel.json` legado, pois a documentação atual informa que o suporte Django tem detecção automática.

Depois da configuração das variáveis e da migração, conecte o repositório GitHub ao Vercel e faça o deploy. Se usar domínio próprio, configure também:
- `DJANGO_ALLOWED_HOSTS`: inclua o domínio, por exemplo `seudominio.com,www.seudominio.com`
- `DJANGO_CSRF_TRUSTED_ORIGINS`: inclua as origens HTTPS completas, por exemplo `https://seudominio.com,https://www.seudominio.com`

O `DATABASE_URL` deve permanecer privado e nunca deve ser enviado em mensagens ou commits.
