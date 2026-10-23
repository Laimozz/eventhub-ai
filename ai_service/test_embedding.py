import sys
import numpy as np
import db
import engine

sys.stdout.reconfigure(encoding='utf-8')

print('--- TEST 1: SYNCING EVENTS TO CHROMADB ---')
pending = db.fetch_pending_sync_events()
print(f'Pending events from outbox: {len(pending)}')
count = engine.sync_events_to_vectordb(pending)
print(f'Synced {count} events to ChromaDB!')
db.mark_sync_logs_processed([e['event_id'] for e in pending])

print('Total events in ChromaDB:', engine.event_collection.count())

print('\n--- TEST 2: TESTING USER EMBEDDING ---')
# Test User 13 (Tech lover)
vec13, contribs13, count13 = engine.get_user_embedding_summary(db.fetch_user_timeline(13))
print(f'User 13 (Tech Lover): Vector dim={len(vec13)}, Norm={round(float(np.linalg.norm(vec13)), 4)}, Contrib events={count13}')
for c in contribs13:
    print(f'  -> #{c["event_id"]} {c["event_title"]} (Action: {c["action_type"]}, Weight: {c["effective_weight"]})')

# Test User 14 (Music fan)
vec14, contribs14, count14 = engine.get_user_embedding_summary(db.fetch_user_timeline(14))
print(f'\nUser 14 (Music Fan): Vector dim={len(vec14)}, Norm={round(float(np.linalg.norm(vec14)), 4)}, Contrib events={count14}')
for c in contribs14:
    print(f'  -> #{c["event_id"]} {c["event_title"]} (Action: {c["action_type"]}, Weight: {c["effective_weight"]})')

print('\n--- TEST 3: RECOMMENDATION RANKING ---')
candidates = db.fetch_available_candidate_ids()
recs13 = engine.rank_candidates_for_user(db.fetch_user_timeline(13), candidates, top_k=3)
print('Top 3 recommended for User 13 (Tech):')
for r in recs13:
    print(f'  [{r["similarity_score"]}] #{r["event_id"]} {r["title"]} ({r["category"]})')

recs14 = engine.rank_candidates_for_user(db.fetch_user_timeline(14), candidates, top_k=3)
print('\nTop 3 recommended for User 14 (Music):')
for r in recs14:
    print(f'  [{r["similarity_score"]}] #{r["event_id"]} {r["title"]} ({r["category"]})')
