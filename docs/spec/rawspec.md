


Problem Defintion:
    Build a Knowledge AI assistant that can answer questions based on the Principles of Public Health PDF (inside raw folder)


Assumption:

     - The user chats only in english
     - No documents can be uploaded in the chat window
     - The solution is designed to handleV small scale concurrent users. It needs to be tested and tuned for large scale userbase 
     - The solution doesnt have any user authentication module, hence wont be able to identify individual users 


High level  design:

1. Knowledgebase Ingestion:

    Knowledge ingestion will have 4 sub-modules: 
        - Document parsing : Take the raw document , process and convert into into a text or markdown format preserving the original structure and content of the input document 
        - Chunking & Indexing: This submodule will break the documents into smaller pieces and index into vector store. The chunking & indexing techniques needs to be iterated a bit to lockdown the one which provides the best retrieval accuracy. For each chunk metadata may to be created to improve the retrieval accuracy
        - Kowledge updation: this sub-module will handle any updates to the knowledge base
        - Metrics collector: Throughout the entire knowledge ingestion flow there needs to be mechanism to collect the relevant metrics like total number of pages, chunks, pages where updates have happened incase of udpates , total time taken etc. These metrics needs to be tracked and stored in database like sql lite

    Key design considerations:
        - Knowledge Parsing: All answers should be grounded based on the source pages. Hence during parsing this information needs to be preserved. There are lot of digarams in the book. The diagrams needs to be linked with specific paragraphs.Structure of the input pdf should be preserved. 
        - Knowledge updation: If any change in the input document, then only the pages that are modified should be processed. This means the page needs to be located first between the incoming and existing document through hashing or character/words overlap. The only those pages needs to be then parsed through OCR or Vision Language models 
        - Chunking & indexing : Different types of chunking needs to be tried and one needs to be locked down. The evaluation needs to be done based on some eval queries: Some sample eval queries which cover answers from single page, multiple pages, requires interpretation of images. 
        - metrics collection: The metrics collected needs to be displayed in a neat format in console. Adding metrics should be easy. 

    Leverage python to build teh knowledge ingestion workflow. This can be a batch job either triggered on demand or scheduled. Use IBM docling as document processing framework and docling granite as the Vision language model. First need to test the accuracy without vision language model. Use vision language model only when its necessary
    Cohere for embedding 
    Claude sonnet for metadata generation
    To build the flow I want to choose a minimal workflow engine like prefect. If there are alternatives and lightweight do suggest. Remember it needs to be minimal with a minimal UI

2. Generation Engine:

    Generation engine will be responsible to take in the user query (single/multi-turn) and then respond with the answer

    Sub-modules:
    1. NLU/Query Understanding:
        This piece would take the incoming customer query, historical chats (withtin the session), any other semantic knowledge and then rephrase the query accordingly 
    
    2. Retrieval & retrospection:
        This submodule will retrieve the knowledge from vector database based. Post the context is retrieved, this checks whether to answer the query its enough if not it might add more context to the query and then retrive again. Thsi loop can go on until max 3 times(need to keep this configurable).
        The retriever needs to be evaluated based on the 

    3. Generation:
        Generates the answer based on the input query, Takes the rephrased user query, may be the some memory as well and then generates text in user friendly manner 

    4. Memory condenstaion:
        After certain number of exchanges, the memory needs to be handled or condensed. Key facts needs to be extracted which might be useful for the user 

    5. Guardrails:
        Guardrail checks are done once the user query is taken in (raw query) before reqching NLU module. Also one check is done after the generation piece before reaching the user 

    6. Semantic Cache:
        A minimal cache whcih can be reused incase same question is asked again. Y

    Leverage fastapi for building backend headless generation engine and pydantic as  agent development framework
    Claude sonnet for metadata generation
    Cohere for embedding
    For cache - you can explore using flyio upstash redis with semantic search for this

3. Evaluation:

    The objective of evaluation module is to make sure all the answers are grounded , detect hallucination, toxicity. Evaluation happens in two stages, one pre-deployment and then post deployment. Pre-deployment evaluation will be triggered whenever there is any change in code or prompt , then post deployment samples of live conversations needs to be extracted to evalution thorugh reference free evaluations 

    1. Golden dataset: This is a collection of Q&A with single and multi-turn conversation to test the efficacy of the chatbot.Below are the categories which evaluation set needs to cover 
        - Faithfulness - all answers needs to be grounded based on the retrieved context
        - context relevancy - For given query are relevant context pulled ?
        - Answer relevancy - Is the generated answer relevant to the query 
        - Security related metrics - prompt injection, toxicity 
        - Tonality - keeping the answer concise, in userfriendly manner. Things like reducing use of lot of technical terms

        All questions in golden dataset should have answers and the reference chunks from which the answers were generated. So the faithfulness, context relevancy and answer relevancy 
        are all evaluated against the target answers. 

    2. Live Evaluation: Live evaluation happens post deployment. Samples of converstaion traces should be taken and then evaluated for three things: This needs to leverage reference free evaluation like RAGAS
        - context relevancy
        - faithfullness 
        - answer relevancy

    3. Evaluators: The job of evaluators is to evaluate the generation engine based on the questions in 
       - golden dataset against the reference answers for pre-deployment
       - user query and generated answer for post deployment in live monitoring 
       
       There are two types of evaluators - 
        1) code based evaluators - Code based evaluators check the response structure, the chunks retrieved 
        2) LLM as judge - LLM as judge evaluates the answers generated by the generation engine. There needs to be a process to align the LLM as judge with human judge. Keep this a optional now, if the time permits, will come back to this. 

    Leverage python and pydantic ai to build the evaluators as batch job
    Claude Opus & GPT Astra as judge models
    To build the flow I want to choose a minimal workflow engine like prefect. If there are alternatives and lightweight do suggest. Remember it needs to be minimal with a minimal UI


4. Data Storage:
    The solution will have three types of data storage
        - Object storage/local storage - This will store the raw pdf documents and then the parsed documents. 
        - SQl lite - this is to store all the stats, run time metrics for monitoring , logging 
        - Vector database (chroma db) - chunked & embedded documents will be indexed into chroma db
    
    Fly.io Tigris as object storage
    SQL Lite as local database 
    Chroma public account 

5. Observability & monitoring:
    - This module is to make sure that generation, evaluation and ingestion flows wherever llm calls are made, interaction with vector datase are all logged as traces and spans for observability in a cloud platfrom  -  langfuse public free account 


6. Chat UI - Simple chat UI with seperate session for each chat. The historical chats should be availabel in the left hand side similar to claude or chatgpt. Leverage simple html and javascript for this. 


Use flyio as the cloud compute engine
UV for package managemnt
Entire solution needs to continerised

Implementation Design: Build ingestion and evaluation as independend batch jobs which can be scheduled or event triggered. Use flyio as the compute engine. Answer engine is a fastapi based application 


