# S1 spike: answers to read aloud

The interviewer asks its own questions, so pick the answer that fits best. It does not
have to match exactly: a near miss is a realistic answer too.
Each long answer takes **30–50 seconds** when read calmly. Pause naturally at "..." and
keep the fillers ("uh", "you know"): the transcript must preserve them.

---

## Long answers (need at least 5)

### L1. Tell me about yourself
So, uh, my name is Ivan, and I'm a backend developer with about seven years of experience.
I started with PHP, but for the last five years I've been working mostly with Python and
PostgreSQL. Right now I'm working at a company that builds, you know, a logistics platform,
and my team is responsible for the order processing services. Day to day, I design APIs,
write SQL, review code, and sometimes I help with the infrastructure, like Docker and
Kubernetes. What I like most is, uh, solving performance problems... when something is slow
and you find the real reason, it's really satisfying.

### L2. Your most interesting recent project
The most interesting project recently was, uh, a migration of our order history to a new
schema. We had one huge table, about two hundred million rows, and queries were getting
slower every month. So we decided to partition the table by month. The tricky part was
doing it without downtime... we created the new partitioned table, wrote a background job
that copied the data in small batches, and used a trigger to keep both tables in sync.
After the switch, the main report query went from, like, twelve seconds to under one
second. And honestly, the most important lesson was to test the rollback plan before
the migration, not after.

### L3. A production incident
Let me think... OK, one incident I remember well. On a Friday evening our API suddenly
became very slow, and the error rate went up. At first we thought it was the database,
because the CPU was high. But then we looked at the slow query log and saw that one query
was doing a sequential scan. It turned out that a migration earlier that day had dropped
an index by mistake. So we recreated the index concurrently, and in about ten minutes
everything was back to normal. After that, we added a check in our CI pipeline that
compares the indexes before and after each migration.

### L4. How do you optimize a slow PostgreSQL query
Well, first I always look at the query plan with EXPLAIN ANALYZE, because, you know,
guessing is usually wrong. I check if the planner uses an index or does a sequential scan,
and I compare the estimated rows with the actual rows. If the estimates are very wrong,
I run ANALYZE or increase the statistics target. Then I think about indexes... sometimes
a composite index, or a partial index if we only query a small part of the table. And if
the query is still slow, I try to rewrite it, for example, replace a correlated subquery
with a join or a CTE. Finally I measure again, because every change should be confirmed.

### L5. Design a URL shortener
OK, so for a URL shortener I would start with the requirements... we need to create short
links and redirect users very fast, and the read traffic is much higher than the write
traffic. For the ID, I would use a counter or a random base62 string, about seven
characters. The mapping from short code to the long URL can be stored in PostgreSQL, but
for the redirects I would put a Redis cache in front, because most traffic goes to a small
number of popular links. Then, uh, for scaling, the service is stateless, so we can run
many instances behind a load balancer. And for analytics, I would send click events to a
queue like Kafka and process them asynchronously, so the redirect stays fast.

### L6. Caching strategy and invalidation
Usually I use the cache-aside pattern. The service first checks Redis, and if the key is
not there, it reads from the database and puts the result into the cache with a TTL. The
hard part, as everybody says, is invalidation. For data that changes rarely, a TTL of a few
minutes is enough. But for important data, like prices, we delete the cache key right
after the database transaction commits. We also had a problem with a cache stampede once...
many requests missed the cache at the same time, so we added a short lock, and only one
request rebuilds the value while the others wait.

### L7. Working in a team / disagreement
I think a good example is when I disagreed with a senior colleague about using
microservices for a new feature. He wanted a separate service, and I thought it was too
early, because the team was small and the domain was not clear yet. So, uh, instead of
arguing in the chat, I prepared a short document with the pros and cons of both options
and the cost of maintenance. We discussed it in a meeting, and we agreed to start with a
module inside the monolith, with clear boundaries, so we can extract it later. It worked
well, and I learned that written arguments are much better than long discussions.

### L8. Why are you looking for a new job
Honestly, I'm quite happy with my current team, but I feel that I stopped growing. Most of
my tasks now are, you know, maintenance and small features. I want to work on a product
with more scale and more complex technical problems, especially distributed systems. Also,
I'd like to work in an international team, because I want to improve my English and learn
how other companies build software. So when I saw this position, it looked like a really
good match with what I want to do in the next few years.

---

## Short answers (for small talk and follow-ups)

- "Hi, nice to meet you too. I'm fine, thanks, a bit nervous, but OK."
- "Yes, I'm ready, let's start."
- "Sorry, could you repeat the question, please?"
- "Hmm, let me think for a second..."
- "I'm not sure, but I think it's because the index was not used."
- "I don't know this one, to be honest. Can we skip it?"
- "Yes, we used Docker and Kubernetes for deployment."
- "No, not in production, only in my pet projects."
- "Yes, I have a question: how big is the team, and how do you do code review?"
- "Thank you, it was a pleasure. Have a nice day!"
