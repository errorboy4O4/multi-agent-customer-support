"""Hand-written name and address parts for the 50 fake customers (M2 decision 4).

No Faker: fixed lists keep the output stable across upgrades, and unique first names make
every full name (and so every email) unique by construction (D3 leak check). The data is
invented; phone numbers start with 5 and emails use example.com (context.md §8).
"""

FIRST_NAMES = (
    "Aarav", "Diya", "Kabir", "Ananya", "Vihaan", "Ishita", "Arjun", "Meera", "Rohan", "Sanya",
    "Aditya", "Kavya", "Siddharth", "Tanvi", "Nikhil", "Pooja", "Rahul", "Sneha", "Varun", "Riya",
    "Karthik", "Lakshmi", "Manish", "Nandini", "Pranav", "Shreya", "Yash", "Aditi", "Harsh",
    "Divya", "Gaurav", "Neha", "Akash", "Bhavana", "Chirag", "Farhan", "Gayatri", "Imran",
    "Jasleen", "Kunal", "Lavanya", "Mohit", "Naveen", "Pallavi", "Rajat", "Simran", "Tushar",
    "Uma", "Vikram", "Zoya",
)  # fmt: skip

SURNAMES = (
    "Sharma", "Iyer", "Reddy", "Nair", "Banerjee", "Patel", "Gupta", "Menon", "Joshi", "Kulkarni",
    "Singh", "Das", "Rao", "Pillai", "Chatterjee", "Shah", "Verma", "Bhat", "Desai", "Mishra",
    "Khan", "Kaur", "Agarwal", "Mukherjee", "Naidu", "Pandey", "Saxena", "Hegde", "Ghosh",
    "Mehta", "Chauhan", "Kapoor", "Bose", "Shetty", "Yadav", "Malhotra", "Sinha", "Krishnan",
    "Dutta", "Thakur", "Jain", "Bhattacharya", "Kamath", "Tiwari", "Arora", "Prasad", "Gill",
    "Sethi", "Chopra", "Varghese",
)  # fmt: skip

STREETS = (
    "Gulmohar Lane", "Neem Road", "Ashoka Street", "Lotus Cross Road", "Banyan Avenue",
    "Jasmine Street", "Peepal Marg", "Tulsi Lane", "Champak Road", "Mango Grove Street",
)  # fmt: skip

# (area, city, PIN code): real localities, invented house numbers and streets.
LOCALITIES = (
    ("Indiranagar", "Bengaluru", "560038"),
    ("Kothrud", "Pune", "411038"),
    ("Andheri West", "Mumbai", "400058"),
    ("Salt Lake", "Kolkata", "700091"),
    ("Banjara Hills", "Hyderabad", "500034"),
    ("Anna Nagar", "Chennai", "600040"),
    ("Malviya Nagar", "Jaipur", "302017"),
    ("Gomti Nagar", "Lucknow", "226010"),
    ("Navrangpura", "Ahmedabad", "380009"),
    ("Kakkanad", "Kochi", "682030"),
)
