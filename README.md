# Agent FanTravel

Agent autonome qui suit les comptes **Facebook** et **Instagram** de FanTravel, répond aux
commentaires et messages, like les interactions positives, masque le spam, et propose à Momo
(par Telegram) les réponses délicates et les publications de supporters à aller commenter.

- **Où il tourne :** GitHub Actions (gratuit), 4 passages par jour + relevé des validations
  Telegram toutes les 2 heures.
- **Cerveau :** Claude Code, branché sur l'abonnement Claude (jeton `CLAUDE_CODE_OAUTH_TOKEN`).
- **Mémoire et quota :** tables `agent_*` dans le projet Supabase existant.
- **Règle d'or :** Claude ne touche jamais aux comptes Meta. Il lit ses skills et rend du JSON ;
  le code Python vérifie tout (liens, longueur, quotas) avant d'agir.

## Comment se passe un passage

1. Relève les clics Telegram (✅ / ✖️) et exécute ce que Momo a validé.
2. Lit les nouveaux commentaires, messages privés, identifications et (si activé) hashtags.
3. **Rien de nouveau → arrêt. Aucun crédit Claude consommé.**
4. Tri par le modèle léger (Haiku) : `ignore`, `like`, `reply`, `hide`, `escalate`, `propose`.
5. Rédaction par le modèle fort (Sonnet), seulement pour ce qui demande un texte.
6. Garde-fous (`agent/guards.py`) puis action, ou envoi sur Telegram pour validation.

| Ce que l'agent fait seul | Ce qui passe par Momo (Telegram) |
| --- | --- |
| Répondre aux questions et commentaires positifs sur nos publications | Critiques, bugs, plaintes : brouillon à valider |
| Répondre aux messages privés (moins de 24 h) | Insultes, menaces : bouton « Masquer » |
| Liker les commentaires et identifications sympas | Publications trouvées par hashtag : commentaire suggéré à poster soi-même + bouton « Liker » |
| Masquer le spam évident | Partenariats, presse, cas douteux |

## Quota journalier

Réglé dans `config/agent.yaml`, section `quota` :

| Plafond | Valeur de départ |
| --- | --- |
| Coût Claude par jour (équivalent $ renvoyé par Claude Code) | 0,50 $ |
| Coût Claude par appel (`--max-budget-usd`) | 0,15 $ |
| Appels Claude par jour | 10 |
| Réponses publiques / likes / messages privés / masquages par jour | 20 / 30 / 15 / 10 |
| Propositions Telegram par jour | 15 |

Quand un plafond Claude est atteint, l'agent se met en pause jusqu'à minuit (heure de Paris)
et prévient une fois sur Telegram. Le suivi est dans la table `agent_daily_usage`.

---

## Installation pas à pas

Compte environ 1 heure. Les étapes 1 à 3 donnent les secrets à coller à l'étape 5.

### 1. Supabase (5 min)

1. Ouvre ton projet Supabase → **SQL Editor** → colle le contenu de `supabase/schema.sql` → **Run**.
2. **Project Settings → API Keys** : section **Secret keys**, copie la clé `sb_secret_...`
   (à ne jamais mettre dans l'app). L'ancienne clé `service_role` (onglet *Legacy API Keys*)
   marche aussi, mais Supabase l'abandonne fin 2026.
3. L'**URL du projet** (`https://xxxx.supabase.co`) est dans **Project Settings → Data API**,
   ou sur la page d'accueil du projet (bouton **Connect**).

### 2. Bot Telegram (5 min)

1. Dans Telegram, écris à **@BotFather** → `/newbot` → choisis un nom (ex. « FanTravel Agent »).
   Note le **jeton** qu'il te donne.
2. Ouvre la conversation avec ton nouveau bot et envoie-lui « bonjour ».
3. Dans un navigateur, ouvre `https://api.telegram.org/bot<JETON>/getUpdates` et note le nombre
   dans `"from":{"id": ...}` : c'est ton **chat id**. Seuls les clics venant de cet id sont acceptés.

### 3. Meta : Page, Instagram et jeton (30–45 min)

**Prérequis**

- La Page Facebook FanTravel existe.
- Le compte Instagram FanTravel est un **compte professionnel** (Paramètres → Type de compte)
  et il est **lié à la Page** (Meta Business Suite → Paramètres → Comptes Instagram).
- Les deux appartiennent à un **portefeuille business** dans Meta Business Suite.

**Créer l'app**

1. Va sur [developers.facebook.com](https://developers.facebook.com) → **Mes apps → Créer une app**
   → type **Business** → rattache-la au portefeuille business FanTravel.
2. Ajoute les produits **Instagram** (API avec connexion Facebook) et **Messenger**.

**Créer un jeton qui n'expire pas (utilisateur système)**

1. Meta Business Suite → **Paramètres de l'entreprise → Utilisateurs → Utilisateurs système →
   Ajouter** → rôle **Admin**.
2. **Attribuer des éléments** : la Page FanTravel (contrôle total) et l'app.
3. **Générer un jeton** → choisis l'app → expiration **Jamais** → coche les permissions :
   `pages_show_list`, `pages_read_engagement`, `pages_read_user_content`,
   `pages_manage_engagement`, `pages_messaging`, `business_management`,
   `instagram_basic`, `instagram_manage_comments`, `instagram_manage_messages`,
   `instagram_manage_engagement`.
4. Avec ce jeton, ouvre dans le navigateur :
   `https://graph.facebook.com/v24.0/me/accounts?access_token=<JETON_SYSTÈME>`
   - `id` = **FB_PAGE_ID**
   - `access_token` = jeton de Page → c'est lui le **META_ACCESS_TOKEN**
5. Puis : `https://graph.facebook.com/v24.0/<FB_PAGE_ID>?fields=instagram_business_account&access_token=<META_ACCESS_TOKEN>`
   → `instagram_business_account.id` = **IG_USER_ID**

> **À savoir.** Selon les permissions, Meta peut demander une **vérification d'entreprise** et un
> **App Review** (« accès avancé »), surtout pour répondre en privé à des personnes qui n'ont pas de
> rôle sur l'app. Démarre en simulation (étape 6) : le résumé du passage indique quelles sources
> renvoient une erreur de permission.
>
> La **recherche par hashtag** demande en plus la fonctionnalité « Instagram Public Content Access ».
> Elle est désactivée par défaut (`hashtags.enabled: false`).

### 4. Jeton Claude (5 min)

Sur ton ordinateur (Node.js requis) :

```bash
npm install -g @anthropic-ai/claude-code
claude setup-token
```

Connecte-toi avec ton compte Claude : la commande affiche un **jeton longue durée** lié à ton
abonnement. C'est le **CLAUDE_CODE_OAUTH_TOKEN**. Les passages de l'agent consomment les mêmes
limites que ton usage habituel de Claude : c'est pour ça que le quota existe.

### 5. Secrets GitHub

Dépôt → **Settings → Secrets and variables → Actions → New repository secret** :

| Secret | Valeur |
| --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN` | étape 4 |
| `META_ACCESS_TOKEN` | jeton de Page, étape 3 |
| `FB_PAGE_ID` | étape 3 |
| `IG_USER_ID` | étape 3 |
| `TELEGRAM_BOT_TOKEN` | étape 2 |
| `TELEGRAM_CHAT_ID` | étape 2 |
| `SUPABASE_URL` | étape 1 |
| `SUPABASE_SERVICE_KEY` | étape 1 (clé secrète `sb_secret_...`) |

### 6. Premier passage en simulation

1. Onglet **Actions → Agent FanTravel → Run workflow** → mode `full`, **dry_run coché** → Run.
2. Ouvre le passage : le **résumé** liste chaque interaction et ce que l'agent aurait fait.
   En simulation, rien n'est publié, rien n'est envoyé sur Telegram, rien n'est marqué comme vu.
   Seuls les appels à Claude sont réels (et comptés dans le quota).
3. Si tout te va, la planification automatique prend le relais (sans simulation).
   Pour couper l'agent : **Actions → Agent FanTravel → ⋯ → Disable workflow**.

---

## Régler l'agent

| Je veux… | Où |
| --- | --- |
| Changer le ton, les faits sur l'app, les langues | `.claude/skills/fantravel-voix/SKILL.md` |
| Changer quand il répond, like, escalade | `.claude/skills/tri-interactions/SKILL.md` |
| Changer le style et les exemples de réponses | `.claude/skills/redaction-reponses/SKILL.md` |
| Changer les critères de prospection | `.claude/skills/prospection-hashtags/SKILL.md` |
| Changer la modération | `.claude/skills/moderation/SKILL.md` |
| Changer les quotas, modèles, autonomie, campagnes et hashtags | `config/agent.yaml` |
| Changer les horaires | `.github/workflows/agent.yml` (heures en UTC) |

Ajouter une campagne de match (ses hashtags sont scannés de J-3 à J+1) :

```yaml
campagnes:
  - nom: "Zamalek – Club Africain"
    match: "2026-11-28"
    langue: "ar"
    hashtags: ["zamalek", "clubafricain"]
```

## Minutes GitHub Actions

Dépôt privé : 2 000 minutes gratuites par mois. Estimation : 4 passages complets × ~3 min +
12 relevés × ~1 min par jour ≈ **720 min/mois**. Le suivi est dans **Settings → Billing**.

## Limites connues

- Les **@mentions dans la légende** d'une publication et les mentions en **story** ne sont pas
  relevées (il faudrait un serveur toujours allumé pour recevoir les webhooks Meta). Les
  identifications sur photo et les commentaires le sont.
- L'agent **ne publie pas** de nouvelles publications : il anime, il ne crée pas de contenu.
- Les validations Telegram sont exécutées au relevé suivant (au plus ~2 h après le clic).
- Un message privé n'a plus de réponse possible au-delà de 24 h (règle Meta).

## Développement

```bash
pip install -r requirements.txt pytest
python -m pytest -q                       # tests hors ligne
MOCK=1 python -m agent.main --dry-run     # passage simulé avec tests/fixtures/events.json
```

Sans `SUPABASE_URL`, l'état est gardé localement dans `.state/state.json`.
