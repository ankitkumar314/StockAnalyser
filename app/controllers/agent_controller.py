from fastapi import HTTPException
from app.models.agent import PDFIngestRequest, PDFIngestResponse, QueryRequest, QueryResponse, BatchQuestionRequest, BatchQuestionResponse, QuestionAnswer
from app.agenticAI.vectorDB.main import VectorDBManager
from app.agenticAI.llm_Model import LLMFactory
from app.agenticAI.Agents.plannerAgent import PlannerAgent
from app.agenticAI.Agents.retriverAgent import RetrieverAgent
from app.agenticAI.Agents.answerAgent import AnswerAgent
from app.agenticAI.Agents.evaluatorAgent import EvaluatorAgent
from app.agenticAI.langraph import RAGGraph
from app.agenticAI.langsmith_config import langsmith_config
from app.services.summary_cache_service import SummaryCacheService
from app.services.concall_questions import CONCALL_QUESTIONS
from app.services.concall_calls import unwrap_pdf_viewer
from app.database.connection import DatabaseConnection
import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

# batch evaluate: one run per (stock, quarter) at a time, so parallel requests never pay for the same call twice
_run_locks: dict = {}
_locks_guard = threading.Lock()


class AgentController:
    def __init__(self):
        try:
            self.vector_db_manager = VectorDBManager()
        except Exception as e:
            raise Exception(f"Error initializing AgentController: {str(e)}")
    
    def ingest_pdf(self, request: PDFIngestRequest) -> PDFIngestResponse:
        try:
            if request is None:
                raise HTTPException(status_code=400, detail="Request cannot be None")
            
            if request.pdf_url is None or request.pdf_url.strip() == "":
                raise HTTPException(status_code=400, detail="PDF URL cannot be empty")
            
            doc_id, vectorstore, chunks = self.vector_db_manager.ingest_and_store(request.pdf_url)
            
            
            if doc_id is None:
                raise HTTPException(status_code=500, detail="Failed to create vector store")
            
            response = PDFIngestResponse(
                doc_id=doc_id,
                message="PDF ingested successfully",
                chunks_count=len(chunks)
            )
            
            return response
            
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error ingesting PDF: {str(e)}")
    
    def query(self, request: QueryRequest) -> QueryResponse:
        try:
            if request is None:
                raise HTTPException(status_code=400, detail="Request cannot be None")
            
            if request.query is None or request.query.strip() == "":
                raise HTTPException(status_code=400, detail="Query cannot be empty")
            
            if request.doc_id is None or request.doc_id.strip() == "":
                raise HTTPException(status_code=400, detail="Document ID cannot be empty")
            
            vectorstore = self.vector_db_manager.load_vector_store(request.doc_id)
            
            if vectorstore is None:
                raise HTTPException(status_code=404, detail=f"Vector store not found for doc_id: {request.doc_id}")
            
            run_metadata = {
                "doc_id": request.doc_id,
                "query": request.query,
                "endpoint": "query"
            }
            
            planner = PlannerAgent(LLMFactory.get_deepseek(
                metadata={**run_metadata, "agent": "planner"}
            ))
            retriever = RetrieverAgent(vectorstore)
            answerer = AnswerAgent(LLMFactory.get_deepseek(
                metadata={**run_metadata, "agent": "answerer"}
            ))
            evaluator = EvaluatorAgent(LLMFactory.get_evaluator_model(
                metadata={**run_metadata, "agent": "evaluator"}
            ))
            
            graph = RAGGraph(planner, retriever, answerer, evaluator).compile()
            
            langsmith_run_config = langsmith_config.get_run_config(
                run_name=f"query-{request.doc_id[:8]}",
                tags=["rag", "query", "production"],
                metadata=run_metadata
            )
            
            result = graph.invoke(
                {
                    "query": request.query,
                    "iteration_count": 0,
                    "max_iterations": 3,
                    "messages": [],
                    "previous_contexts": [],
                    "previous_answers": [],
                    "memory": {}
                },
                config=langsmith_run_config if langsmith_run_config else None
            )
            
            if result is None or "final_answer" not in result:
                raise HTTPException(status_code=500, detail="Failed to get answer from agent")
            
            response = QueryResponse(
                query=request.query,
                answer=result["final_answer"],
                doc_id=request.doc_id
            )
            
            return response
            
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error processing query: {str(e)}")

            
    def get_graph_visualization(self):
        try:
            planner = PlannerAgent(LLMFactory.get_deepseek(enable_tracing=False))
            retriever = RetrieverAgent(None)  
            answerer = AnswerAgent(LLMFactory.get_deepseek(enable_tracing=False))
            evaluator = EvaluatorAgent(LLMFactory.get_evaluator_model(enable_tracing=False))

            graph = RAGGraph(planner, retriever, answerer, evaluator)
            graph.save_graph_visualization()

            return {"message": "Graph saved to rag_graph.png"}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error generating graph: {str(e)}")
    
    # ------------------------------------------------------------------ batch evaluate
    # One concall summary row per (stock, quarter). Both entry points below look that row up first and save
    # into it, so a quarter summarised by one path is never summarised again (or stored twice) by the other.

    def batch_evaluate(self, request: BatchQuestionRequest) -> BatchQuestionResponse:
        """Route: doc_id sent -> evaluate_document, otherwise -> evaluate_stock_concall."""
        try:
            if request is None:
                raise HTTPException(status_code=400, detail="Request cannot be None")
            if request.doc_id:
                return self.evaluate_document(request)
            return self.evaluate_stock_concall(request)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error in batch evaluation: {str(e)}")

    def evaluate_document(self, request: BatchQuestionRequest) -> BatchQuestionResponse:
        """
        Summarise an already-ingested transcript (doc_id). ticker + quarter_date say which stock and quarter it
        belongs to, so the answers land in the same row the ticker path uses. No tracking check, no ingest.
        """
        self._stock_tracking(request.ticker)  # 404 if unknown
        stored = SummaryCacheService.get_quarter_answers(request.ticker, request.quarter_date)
        if stored is None:
            # the doc_id must not already belong to another stock or quarter
            linked = SummaryCacheService.get_document_link(request.doc_id)
            if linked and linked[0] and linked[1] and \
                    (linked[0].upper(), linked[1]) != (request.ticker.upper(), request.quarter_date):
                raise HTTPException(status_code=409, detail=f"doc_id {request.doc_id} is already summarised for "
                                    f"{linked[0]} {linked[1]}, not {request.ticker} {request.quarter_date}")
        found = self._stored_response(request, stored)
        if found:
            return found
        if request.dry_run:
            return self._skipped(request, "dry run: would summarise")
        return self._run_once(request, lambda: self._run_questions(request.doc_id, request))

    def evaluate_stock_concall(self, request: BatchQuestionRequest) -> BatchQuestionResponse:
        """
        Summarise a stock's concall from its transcript URL. Checks, cheapest first, before any ingest or LLM:
        the stock must be tracked, the quarter must not be summarised yet, dry_run stops here.
        """
        if self._stock_tracking(request.ticker) is False:
            return self._skipped(request, "stock is not tracked: no LLM call made")
        found = self._stored_response(request, SummaryCacheService.get_quarter_answers(request.ticker,
                                                                                         request.quarter_date))
        if found:
            return found
        if request.dry_run:
            return self._skipped(request, "dry run: would ingest and summarise")

        def ingest_and_run():
            pdf_url = unwrap_pdf_viewer(request.concall_url) or request.concall_url
            doc_id = self.ingest_pdf(PDFIngestRequest(pdf_url=pdf_url, ticker=request.ticker)).doc_id
            return self._run_questions(doc_id, request)

        return self._run_once(request, ingest_and_run)

    # shared steps
    @staticmethod
    def _stock_tracking(ticker: str):
        """stocks.is_tracking; 404 for an unknown stock. None when the DB is off (guards then can't apply)."""
        tracking = SummaryCacheService.get_tracking(ticker)
        if tracking is None and DatabaseConnection.is_enabled():
            raise HTTPException(status_code=404, detail=f"Stock with ticker {ticker} not found")
        return tracking

    @staticmethod
    def _skipped(request: BatchQuestionRequest, reason: str) -> BatchQuestionResponse:
        return BatchQuestionResponse(doc_id=request.doc_id, total_questions=len(CONCALL_QUESTIONS),
                                     results=[], skipped_reason=reason)

    @staticmethod
    def _stored_response(request: BatchQuestionRequest, found) -> Optional[BatchQuestionResponse]:
        """`found` = get_quarter_answers(ticker, quarter). Stored answers for (stock, quarter), else for the
        doc_id; None when there are none yet."""
        if found is not None:
            answers, owner, document_id = found
            logger.info(f"batch-evaluate {request.ticker} {request.quarter_date}: already summarised"
                        f"{'' if owner == request.ticker else f' under {owner}'}")
            doc_id = document_id or request.doc_id
        elif request.doc_id and (answers := SummaryCacheService.get_cached_answers(request.doc_id)) is not None:
            doc_id = request.doc_id
            # an older row saved with only the doc_id: tie it to this stock and quarter, so the ticker path
            # finds it next time instead of creating a second row
            SummaryCacheService.save_answers(document_id=doc_id, answers=answers, ticker=request.ticker,
                                             quarter_date=request.quarter_date, concall_url=request.concall_url)
        else:
            return None
        return BatchQuestionResponse(
            doc_id=doc_id, total_questions=len(CONCALL_QUESTIONS), cached=True,
            results=[QuestionAnswer(question=q, answer=a, iteration_count=0)
                     for q, a in zip(CONCALL_QUESTIONS, answers)])

    def _run_once(self, request: BatchQuestionRequest, run) -> BatchQuestionResponse:
        """One run per (stock, quarter) at a time in this process, whichever entry point started it."""
        key = f"{request.ticker.upper()}|{request.quarter_date}"
        with _locks_guard:
            lock = _run_locks.setdefault(key, threading.Lock())
        if not lock.acquire(blocking=False):
            return self._skipped(request, "a batch-evaluate for this stock and quarter is already running")
        try:
            # a run that finished between the caller's check and this lock has saved the quarter already
            found = self._stored_response(request, SummaryCacheService.get_quarter_answers(request.ticker,
                                                                                             request.quarter_date))
            return found or run()
        finally:
            lock.release()

    def _run_questions(self, doc_id: str, request: BatchQuestionRequest) -> BatchQuestionResponse:
        """The LLM part: RAG graph over the 5 questions; saves to the (stock, quarter) row only if all 5 succeed."""
        STATIC_QUESTIONS = CONCALL_QUESTIONS
        vectorstore = self.vector_db_manager.load_vector_store(doc_id)
        
        if vectorstore is None:
            raise HTTPException(status_code=404, detail=f"Vector store not found for doc_id: {doc_id}")
        
        run_metadata = {
            "doc_id": doc_id,
            "endpoint": "batch_evaluate"
        }
        
        planner = PlannerAgent(LLMFactory.get_deepseek(
            metadata={**run_metadata, "agent": "planner"}
        ))
        retriever = RetrieverAgent(vectorstore)
        answerer = AnswerAgent(LLMFactory.get_deepseek(
            metadata={**run_metadata, "agent": "answerer"}
        ))
        evaluator = EvaluatorAgent(LLMFactory.get_evaluator_model(
            metadata={**run_metadata, "agent": "evaluator"}
        ))
        
        graph = RAGGraph(planner, retriever, answerer, evaluator).compile()
        
        results = []
        
        for idx, question in enumerate(STATIC_QUESTIONS):
            try:
                langsmith_run_config = langsmith_config.get_run_config(
                    run_name=f"batch-q{idx+1}-{doc_id[:8]}",
                    tags=["rag", "batch", "evaluation"],
                    metadata={**run_metadata, "question_index": idx}
                )
                
                result = graph.invoke(
                    {
                        "query": question,
                        "iteration_count": 0,
                        "max_iterations": 3,
                        "messages": [],
                        "previous_contexts": [],
                        "previous_answers": [],
                        "memory": {}
                    },
                    config=langsmith_run_config if langsmith_run_config else None
                )
                
                if result is None or "final_answer" not in result:
                    answer = "Failed to generate answer"
                    iteration_count = 0
                else:
                    answer = result["final_answer"]
                    iteration_count = result.get("iteration_count", 0)
                
                results.append(QuestionAnswer(
                    question=question,
                    answer=answer,
                    iteration_count=iteration_count
                ))
                
            except Exception as e:
                results.append(QuestionAnswer(
                    question=question,
                    answer=f"Error: {str(e)}",
                    iteration_count=0
                ))
        
        all_succeeded = all(
            not r.answer.startswith("Error:") and r.answer != "Failed to generate answer"
            for r in results
        )
        if all_succeeded:
            SummaryCacheService.save_answers(
                document_id=doc_id,
                answers=[r.answer for r in results],
                ticker=request.ticker,
                quarter_date=request.quarter_date,
                concall_url=request.concall_url
            )

        response = BatchQuestionResponse(
            doc_id=doc_id,
            total_questions=len(STATIC_QUESTIONS),
            results=results,
            cached=False
        )

        return response

    def get_cost_summary(self):
        """
        Get summary of LLM costs and token usage.
        
        Returns:
            Dictionary with cost and usage statistics
        """
        try:
            summary = LLMFactory.get_cost_summary()
            return {
                "status": "success",
                "langsmith_enabled": langsmith_config.enabled,
                "langsmith_project": langsmith_config.project_name if langsmith_config.enabled else None,
                **summary
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error getting cost summary: {str(e)}")
    
    def predict_query_cost(self, query: str, doc_id: str):
        """
        Predict cost for a query before execution.
        
        Args:
            query: The query string
            doc_id: Document ID
            
        Returns:
            Cost prediction
        """
        try:
            estimated_input = len(query.split()) * 2 * 3
            estimated_output = 500
            
            planner_cost = LLMFactory.predict_cost("deepseek-reasoner", estimated_input, 100)
            answerer_cost = LLMFactory.predict_cost("deepseek-reasoner", estimated_input * 5, estimated_output)
            evaluator_cost = LLMFactory.predict_cost("deepseek-chat", estimated_input * 3, 200)
            
            total_predicted = (
                planner_cost["predicted_cost"]["total"] +
                answerer_cost["predicted_cost"]["total"] +
                evaluator_cost["predicted_cost"]["total"]
            )
            
            return {
                "status": "success",
                "query": query,
                "doc_id": doc_id,
                "predictions": {
                    "planner": planner_cost,
                    "answerer": answerer_cost,
                    "evaluator": evaluator_cost
                },
                "total_predicted_cost": round(total_predicted, 6),
                "note": "This is an estimate. Actual costs may vary based on context size and iterations."
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error predicting cost: {str(e)}")
    
    def reset_cost_tracking(self):
        """
        Reset cost tracking data.
        
        Returns:
            Success message
        """
        try:
            LLMFactory.reset_cost_tracker()
            return {
                "status": "success",
                "message": "Cost tracking data has been reset"
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error resetting cost tracker: {str(e)}")
