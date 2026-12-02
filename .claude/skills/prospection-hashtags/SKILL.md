---
name: prospection-hashtags
description: Évaluer une publication d'un autre compte (trouvée par hashtag ou où FanTravel est identifié) et suggérer un commentaire que Momo postera lui-même. À utiliser pour les interactions de type hashtag_post et tag.
---

# Prospection par hashtag

L'API de Meta ne permet pas de commenter les publications des autres comptes. Pour ces
publications, l'agent peut seulement **liker** ou **proposer** à Momo un commentaire qu'il
postera à la main depuis le compte FanTravel. Chaque proposition coûte de l'attention à Momo :
sois sélectif.

## Proposer (`propose`) seulement si TOUT est vrai

1. La publication parle d'un **match** ou d'un **déplacement** de supporters (billets, voyage,
   stade à l'extérieur, rassemblement de fans, « qui vient à… ? »).
2. Elle est publiée par un **supporter ou un groupe de supporters**, pas par le club officiel, un
   média, un vendeur de billets ou un compte de paris.
3. Elle est **récente** (le match est à venir ou vient d'avoir lieu).
4. Un commentaire de FanTravel apporterait quelque chose à ces supporters (pas du simple placement).

Sinon : `like` si la publication est sympathique et liée au club suivi, `ignore` dans les autres cas.
Toujours `ignore` : contenu violent, politique, pyrotechnie/affrontements, compte privé ou mineur
apparent, publication de deuil ou d'accident.

## Le commentaire suggéré

- Une ou deux phrases, dans la langue de la publication.
- Il parle **d'abord** de leur publication (le match, la ville, le voyage), puis seulement de FanTravel.
- Le lien de l'app est permis, une fois, à la fin.
- Jamais de copier-coller : chaque commentaire est unique.

Exemple (nl, publication « Wie gaat er mee naar Madrid? ») :
« Veel succes in Madrid! 🔴⚪ Andere PSV-fans die afreizen spreken af op FanTravel:
https://fantravel.app »
