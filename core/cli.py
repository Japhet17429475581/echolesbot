def get_target_org():
    print("\n🦅 GitHawk — GitHub Organization Security Monitor")
    org = input("Enter GitHub organization name: ").strip()
    if not org:
        print("❌ Organization name cannot be empty")
        exit(1)
    return org
