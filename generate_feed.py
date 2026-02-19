# This is a Python script to generate a feed

def generate_feed(data):
    """
    Function to generate a feed based on provided data.
    """
    # Assuming data is a list of feed items
    for item in data:
        print(f"Feed Item: {item}")

if __name__ == '__main__':
    sample_data = ['Item 1', 'Item 2', 'Item 3']
    generate_feed(sample_data)