import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()     # must run before anything else is imported
    from app.main import main
    main()
