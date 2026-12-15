package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Booksv1 extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllBooksHappyPath() {
        Response response = get("/books/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void addNewBook() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "book99");
        params.put("secret", "pass1secret");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void addExistingBook() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "bookTitle77"); // Assuming this book already exists
        params.put("secret", "pass1secret");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void addBookUnauthorizedWithInvalidToken() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "book99");
        params.put("secret", "pass1secret");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void addBookUnauthorizedWithoutToken() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "book99");
        params.put("secret", "pass1secret");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void addDuplicateBook() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "bookTitle85"); // Assuming this book already exists
        params.put("secret", "pass1secret");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAllBooksResponseStructure() {
        Response response = get("/books/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("Books") != null);
    }

    @Test
    public void addBookMissingRequiredParameter() {
        Map<String, Object> params = new HashMap<>();
        params.put("secret", "pass1secret"); // Missing book_title
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void addBookWithEmptyTitle() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "");
        params.put("secret", "pass1secret");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void addBookWithEmptySecret() {
        Map<String, Object> params = new HashMap<>();
        params.put("book_title", "book99");
        params.put("secret", "");
        Response response = post("/books/v1", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}