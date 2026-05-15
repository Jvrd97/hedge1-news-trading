Currents

◐
Comfort on
Profile
Logout
Introduction
Getting Started
Authentication
Rate Limit
Error Responses
API Endpoints
Latest News
Search
SDK
Official SDKs
Currents News API Documentation
Getting Started
New to Currents? Create a free account to get your API key and start making requests.
Step 1: Get Your API Key
To use the Currents API, you need an API key. You can get one by:

Free Account
Sign up for free and get 1,000 daily requests at no cost.

Create Free Account
Existing Account
Login to your account and view your API key in the dashboard.

View API Key
Step 2: Make Your First Request
Here is a simple example to fetch the latest news:

GET https://api.currentsapi.services/v1/latest-news
With cURL
curl -H "Authorization: YOUR_API_KEY" \
  https://api.currentsapi.services/v1/latest-news
With JavaScript (fetch)
fetch('https://api.currentsapi.services/v1/latest-news', {
  headers: {
    'Authorization': 'YOUR_API_KEY'
  }
})
  .then(response => response.json())
  .then(data => console.log(data));
With Python (requests)
import requests

headers = {
  'Authorization': 'YOUR_API_KEY'
}

response = requests.get(
  'https://api.currentsapi.services/v1/latest-news',
  headers=headers
)

data = response.json()
print(data)
Examples by Programming Language (Tab View)
Use the same API call in different client languages.

cURL
JavaScript
Python
R
Request

curl "https://api.currentsapi.services/v1/latest-news?language=en&page_size=3&apiKey=YOUR_API_KEY"
Response Structure (What Every Successful Call Looks Like)
{
  "status": "ok",
  "news": [
    {
      "id": "uuid",
      "title": "string",
      "description": "string",
      "url": "string",
      "author": "string|null",
      "image": "string|null",
      "language": "string",
      "category": ["string", "..."],
      "published": "timestamp string"
    }
  ],
  "page": 1
}
Step 3: Understand API Versions
Currents exposes both /v1 and /v2 paths. V1 remains stable for existing integrations. V2 is the canonical taxonomy path and includes cursor pagination for search.

Category migration note: use /v2/available/categories as the authoritative list for category filtering on /v2/*. The canonical set is: general, society, science_technology, politics_government, economy_business_finance, arts_culture_entertainment, lifestyle_leisure, human_interest, sport, crime_law_justice, education, environment, labour, health, automotive, real_estate. On /v1/* use legacy v1 categories (for example, technology or science instead of science_technology).
Parameter compatibility: keywords, query, start_date, end_date, limit, has_image, has_description, and count_result are only supported on /v1/search and /v2/search. cursor is supported only on /v2/search. Passing these parameters to /v1/latest-news or /v2/latest-news returns 400 Invalid parameters.
Capability	V1	V2
Latest News	/v1/latest-news	/v2/latest-news
Search	/v1/search (offset pagination)	/v2/search (offset + cursor pagination)
Auth Check	/v1/auth, /v1.1/auth	Not available on /v2
Available Filters	/v1/available/*	/v2/available/*
Category Source of Truth	Legacy compatibility path	Canonical category taxonomy
Step 4: Explore the API
Now that you have your API key, you can:

Search for news on specific topics
Filter by country, language, category, author, and domain
Get latest news or search historical articles
Limit results and paginate with page numbers or cursor (/v2/search)
Ready for More?
Explore our full API documentation:

Authentication
Latest News
Search
Troubleshooting
401 Unauthorized
Make sure you're using the correct API key from your dashboard.

429 Too Many Requests
You've exceeded your daily request limit. Check your usage in the dashboard.

Need more help? Contact our support team or check out our pricing plans.

© 2026 Currents API. All rights reserved.

Terms • Privacy